#include <fcitx-utils/event.h>
#include <fcitx-utils/eventloopinterface.h>
#include <fcitx-utils/key.h>
#include <fcitx-utils/keysym.h>
#include <fcitx-utils/log.h>
#include <fcitx/addonfactory.h>
#include <fcitx/addoninstance.h>
#include <fcitx/addonmanager.h>
#include <fcitx/inputcontext.h>
#include <fcitx/instance.h>

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <poll.h>
#include <string>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace {

constexpr size_t kMaxPayloadBytes = 1024 * 1024; // 1 MiB
constexpr int kClientReadTimeoutMs = 200;

std::string getSocketPath() {
    const char *runtimeDir = std::getenv("XDG_RUNTIME_DIR");
    if (runtimeDir && runtimeDir[0] != '\0') {
        return std::string(runtimeDir) + "/whisper-writer-fcitx5.sock";
    }
    return "/tmp/whisper-writer-fcitx5-" + std::to_string(getuid()) + ".sock";
}

void writeAll(int fd, const char *data, size_t len) {
    size_t written = 0;
    while (written < len) {
        ssize_t n = send(fd, data + written, len - written, MSG_NOSIGNAL);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) {
                continue;
            }
            break;
        }
        written += static_cast<size_t>(n);
    }
}

bool readAllWithTimeout(int fd, std::string &out) {
    out.clear();
    char buf[4096];
    while (out.size() < kMaxPayloadBytes) {
        struct pollfd pfd {};
        pfd.fd = fd;
        pfd.events = POLLIN;
        int ret = poll(&pfd, 1, kClientReadTimeoutMs);
        if (ret < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        if (ret == 0) {
            // Timeout waiting for EOF; treat what we have as incomplete.
            return false;
        }
        ssize_t n = recv(fd, buf, sizeof(buf), 0);
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                continue;
            }
            return false;
        }
        if (n == 0) {
            return true; // Clean EOF
        }
        size_t toAppend = static_cast<size_t>(n);
        if (out.size() + toAppend > kMaxPayloadBytes) {
            return false;
        }
        out.append(buf, toAppend);
    }
    return false;
}

class WhisperWriterAddon : public fcitx::AddonInstance {
public:
    explicit WhisperWriterAddon(fcitx::Instance *instance)
        : instance_(instance), socketPath_(getSocketPath()) {
        setupSocket();
    }

    ~WhisperWriterAddon() override { cleanupSocket(); }

private:
    void setupSocket() {
        if (socketPath_.size() >= sizeof(sockaddr_un::sun_path)) {
            FCITX_ERROR() << "WhisperWriter: socket path too long: "
                          << socketPath_;
            return;
        }

        unlink(socketPath_.c_str());

        listenFd_ = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC,
                           0);
        if (listenFd_ < 0) {
            FCITX_ERROR() << "WhisperWriter: socket() failed: "
                          << std::strerror(errno);
            return;
        }

        struct sockaddr_un addr {};
        addr.sun_family = AF_UNIX;
        std::strncpy(addr.sun_path, socketPath_.c_str(),
                     sizeof(addr.sun_path) - 1);

        if (bind(listenFd_, reinterpret_cast<struct sockaddr *>(&addr),
                 sizeof(addr)) < 0) {
            FCITX_ERROR() << "WhisperWriter: bind() failed: "
                          << std::strerror(errno);
            close(listenFd_);
            listenFd_ = -1;
            return;
        }

        chmod(socketPath_.c_str(), 0600);

        if (listen(listenFd_, 8) < 0) {
            FCITX_ERROR() << "WhisperWriter: listen() failed: "
                          << std::strerror(errno);
            cleanupSocket();
            return;
        }

        ioEvent_ = instance_->eventLoop().addIOEvent(
            listenFd_, fcitx::IOEventFlag::In,
            [this](fcitx::EventSourceIO *, int, fcitx::IOEventFlags) {
                handleConnections();
                return true;
            });

        FCITX_INFO() << "WhisperWriter: listening on " << socketPath_;
    }

    void cleanupSocket() {
        ioEvent_.reset();
        if (listenFd_ >= 0) {
            close(listenFd_);
            listenFd_ = -1;
        }
        if (!socketPath_.empty()) {
            unlink(socketPath_.c_str());
        }
    }

    void handleConnections() {
        while (true) {
            int clientFd =
                accept4(listenFd_, nullptr, nullptr, SOCK_NONBLOCK | SOCK_CLOEXEC);
            if (clientFd < 0) {
                if (errno == EAGAIN || errno == EWOULDBLOCK) {
                    break;
                }
                if (errno == EINTR) {
                    continue;
                }
                break;
            }
            handleClient(clientFd);
            close(clientFd);
        }
    }

    void handleClient(int clientFd) {
        std::string payload;
        if (!readAllWithTimeout(clientFd, payload)) {
            const char *resp = "ERR_READ\n";
            writeAll(clientFd, resp, std::strlen(resp));
            return;
        }

        size_t nl = payload.find('\n');
        std::string cmd =
            (nl == std::string::npos) ? payload : payload.substr(0, nl);
        std::string body =
            (nl == std::string::npos) ? std::string() : payload.substr(nl + 1);

        if (cmd == "PING") {
            const char *resp = "OK\n";
            writeAll(clientFd, resp, std::strlen(resp));
            return;
        }

        auto *ic = instance_->mostRecentInputContext();
        if (!ic || !ic->hasFocus()) {
            const char *resp = "NO_FOCUS\n";
            writeAll(clientFd, resp, std::strlen(resp));
            return;
        }

        if (cmd == "COMMIT") {
            if (!body.empty()) {
                ic->commitString(body);
            }
            const char *resp = "OK\n";
            writeAll(clientFd, resp, std::strlen(resp));
            return;
        }

        if (cmd.rfind("BACKSPACE ", 0) == 0) {
            int count = std::atoi(cmd.c_str() + 10);
            if (count > 0 && count <= 1000) {
                fcitx::Key bsKey(FcitxKey_BackSpace);
                for (int i = 0; i < count; ++i) {
                    ic->forwardKey(bsKey, false);
                    ic->forwardKey(bsKey, true);
                }
            }
            const char *resp = "OK\n";
            writeAll(clientFd, resp, std::strlen(resp));
            return;
        }

        const char *resp = "ERR_CMD\n";
        writeAll(clientFd, resp, std::strlen(resp));
    }

    fcitx::Instance *instance_;
    std::string socketPath_;
    int listenFd_ = -1;
    std::unique_ptr<fcitx::EventSourceIO> ioEvent_;
};

class WhisperWriterAddonFactory : public fcitx::AddonFactory {
public:
    fcitx::AddonInstance *create(fcitx::AddonManager *manager) override {
        return new WhisperWriterAddon(manager->instance());
    }
};

} // namespace

FCITX_ADDON_FACTORY(WhisperWriterAddonFactory)
