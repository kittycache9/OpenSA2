/* sa2_apple_compat.h: small stand-ins for Linux-only calls, for the macOS port.
 * Included only under __APPLE__ (the experimental macOS build, docs/macos.md). */
#ifndef SA2_APPLE_COMPAT_H
#define SA2_APPLE_COMPAT_H
#if defined(__APPLE__)
#include <fcntl.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* pipe2(p, O_CLOEXEC): macOS has no pipe2. */
static inline int sa2_pipe_cloexec(int p[2]) {
    if (pipe(p) != 0) return -1;
    (void)fcntl(p[0], F_SETFD, FD_CLOEXEC);
    (void)fcntl(p[1], F_SETFD, FD_CLOEXEC);
    return 0;
}

/* readlink("/proc/self/exe"): the running executable's real path, or -1. */
static inline long sa2_self_exe(char* out, size_t cap) {
    char raw[PATH_MAX];
    uint32_t n = sizeof raw;
    if (_NSGetExecutablePath(raw, &n) != 0) return -1;
    char real[PATH_MAX];
    const char* p = realpath(raw, real) ? real : raw;
    size_t len = strlen(p);
    if (len + 1 > cap) return -1;
    memcpy(out, p, len + 1);
    return (long)len;
}

/* poll(): macOS's poll() often reports no POLLIN on a FIFO or pipe that holds data (measured
 * 2026-11-24: a reader polling a FIFO saw "nothing" on most passes while select() saw the bytes
 * every time), which stalled the relay and the game's stream. This poll waits with select() and
 * then asks poll() for the events it does report (POLLHUP, POLLERR), adding POLLIN/POLLOUT where
 * select() saw them. */
#include <poll.h>
#include <sys/select.h>
#include <sys/time.h>
static inline int sa2_poll_select(struct pollfd *fds, nfds_t n, int timeout_ms) {
    fd_set rd, wr;
    FD_ZERO(&rd); FD_ZERO(&wr);
    int maxfd = -1;
    for (nfds_t i = 0; i < n; i++) {
        fds[i].revents = 0;
        if (fds[i].fd < 0 || fds[i].fd >= FD_SETSIZE) continue;
        if (fds[i].events & POLLIN) FD_SET(fds[i].fd, &rd);
        if (fds[i].events & POLLOUT) FD_SET(fds[i].fd, &wr);
        if (fds[i].fd > maxfd) maxfd = fds[i].fd;
    }
    int r = poll(fds, n, 0);                 /* what poll() already knows, at once */
    if (r != 0) return r;
    struct timeval tv, *tvp = NULL;
    if (timeout_ms >= 0) { tv.tv_sec = timeout_ms / 1000; tv.tv_usec = (timeout_ms % 1000) * 1000; tvp = &tv; }
    int s = select(maxfd + 1, &rd, &wr, NULL, tvp);
    if (s < 0) return -1;                    /* errno from select (EINTR included) */
    r = poll(fds, n, 0);
    if (r < 0) return r;
    int count = 0;
    for (nfds_t i = 0; i < n; i++) {
        if (fds[i].fd >= 0 && fds[i].fd < FD_SETSIZE) {
            if (FD_ISSET(fds[i].fd, &rd)) fds[i].revents |= POLLIN;
            if (FD_ISSET(fds[i].fd, &wr)) fds[i].revents |= POLLOUT;
        }
        if (fds[i].revents) count++;
    }
    return count;
}
#endif
#endif
