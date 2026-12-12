/*
 * sembunyika preload library: LD_PRELOAD=libsembunyika.so SEMBUNYIKA_RELAY=<port>
 *
 * the dynamic linker loads this before libc, so our connect(), getaddrinfo()
 * etc. are found first. we pass anything harmless on to libc's real ones
 * (dlsym(RTLD_NEXT, ...)) and steer the rest into sembunyika's relay:
 *
 * - tcp connect() to a non-loopback address: connect to the relay on
 *   127.0.0.1 instead and do a socks5 handshake (rfc 1928) asking for the
 *   real target. the app gets a socket that is already "connected".
 * - getaddrinfo()/gethostbyname() for a hostname: never ask real dns. hand out
 *   a fake address in 240.0.0.0/4 (reserved, never routed) and remember the
 *   name. connecting to that fake address sends the *name* to the proxy, so
 *   the proxy resolves it (no dns leak). proxychains calls this "proxy_dns".
 * - udp: nothing can go through the relay yet, so udp to anything but
 *   loopback fails, and udp to port 53 (dns) fails everywhere.
 *
 * it can't catch static binaries (no dynamic linker) or setuid programs (the
 * linker ignores LD_PRELOAD for them). sembunyika checks for those first.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

#define FAKE_NET 0xF0000000u /* 240.0.0.0 */
#define FAKE_MASK 0xF0000000u
#define MAX_NAMES 65536

static int (*real_connect)(int, const struct sockaddr *, socklen_t);
static int (*real_getaddrinfo)(const char *, const char *, const struct addrinfo *, struct addrinfo **);
static ssize_t (*real_sendto)(int, const void *, size_t, int, const struct sockaddr *, socklen_t);
static ssize_t (*real_sendmsg)(int, const struct msghdr *, int);

static pthread_mutex_t names_lock = PTHREAD_MUTEX_INITIALIZER;
static char *names[MAX_NAMES];
static unsigned names_used;
static int relay_port;

__attribute__((constructor)) static void init(void) {
    real_connect = dlsym(RTLD_NEXT, "connect");
    real_getaddrinfo = dlsym(RTLD_NEXT, "getaddrinfo");
    real_sendto = dlsym(RTLD_NEXT, "sendto");
    real_sendmsg = dlsym(RTLD_NEXT, "sendmsg");
    const char *p = getenv("SEMBUNYIKA_RELAY");
    relay_port = p ? atoi(p) : 0;
}

/* ── fake dns ── */

static uint32_t fake_for(const char *name) {
    uint32_t ip = 0;
    pthread_mutex_lock(&names_lock);
    for (unsigned i = 0; i < names_used; i++) {
        if (strcasecmp(names[i], name) == 0) {
            ip = FAKE_NET + i + 1;
            break;
        }
    }
    if (!ip && names_used < MAX_NAMES) {
        names[names_used] = strdup(name);
        if (names[names_used]) {
            names_used++;
            ip = FAKE_NET + names_used;
        }
    }
    pthread_mutex_unlock(&names_lock);
    return ip; /* host byte order, 0 if the table is full */
}

static const char *name_for(uint32_t ip) {
    const char *n = NULL;
    if ((ip & FAKE_MASK) != FAKE_NET) return NULL;
    uint32_t i = ip - FAKE_NET - 1;
    pthread_mutex_lock(&names_lock);
    if (i < names_used) n = names[i];
    pthread_mutex_unlock(&names_lock);
    return n;
}

static int is_numeric(const char *node) {
    struct in6_addr a6;
    struct in_addr a4;
    return inet_pton(AF_INET, node, &a4) == 1 || inet_pton(AF_INET6, node, &a6) == 1;
}

static int is_local_name(const char *node) {
    return strcasecmp(node, "localhost") == 0 || strcasecmp(node, "localhost.localdomain") == 0 ||
           strcasecmp(node, "ip6-localhost") == 0;
}

int getaddrinfo(const char *node, const char *service, const struct addrinfo *hints, struct addrinfo **res) {
    if (!real_getaddrinfo) init();
    if (!relay_port || !node || is_numeric(node) || is_local_name(node) ||
        (hints && (hints->ai_flags & AI_NUMERICHOST)))
        return real_getaddrinfo(node, service, hints, res);
    if (hints && hints->ai_family == AF_INET6) return EAI_NONAME; /* fakes are ipv4 only */

    /* let libc parse the service (port) for us with a numeric host */
    struct addrinfo h, *svc = NULL;
    memset(&h, 0, sizeof h);
    if (hints) {
        h.ai_socktype = hints->ai_socktype;
        h.ai_protocol = hints->ai_protocol;
        h.ai_flags = hints->ai_flags & (AI_NUMERICSERV | AI_PASSIVE);
    }
    h.ai_family = AF_INET;
    h.ai_flags |= AI_NUMERICHOST;
    int rc = real_getaddrinfo("0.0.0.0", service, &h, &svc);
    if (rc != 0) return rc;

    uint32_t ip = fake_for(node);
    if (!ip) {
        freeaddrinfo(svc);
        return EAI_AGAIN;
    }
    /* rewrite each result's address to the fake one, keep socktype/port */
    for (struct addrinfo *a = svc; a; a = a->ai_next) {
        struct sockaddr_in *sin = (struct sockaddr_in *)a->ai_addr;
        sin->sin_addr.s_addr = htonl(ip);
        if (hints && (hints->ai_flags & AI_CANONNAME) && a == svc) {
            free(a->ai_canonname);
            a->ai_canonname = strdup(node);
        }
    }
    *res = svc; /* allocated by libc, so libc's freeaddrinfo frees it */
    return 0;
}

struct hostent *gethostbyname(const char *name) {
    static __thread struct hostent he;
    static __thread struct in_addr addr;
    static __thread char *list[2];
    static __thread char namebuf[256];
    struct hostent *(*real)(const char *) = dlsym(RTLD_NEXT, "gethostbyname");
    if (!relay_port || !name || is_numeric(name) || is_local_name(name)) return real(name);
    uint32_t ip = fake_for(name);
    if (!ip) {
        h_errno = TRY_AGAIN;
        return NULL;
    }
    addr.s_addr = htonl(ip);
    list[0] = (char *)&addr;
    list[1] = NULL;
    snprintf(namebuf, sizeof namebuf, "%s", name);
    he.h_name = namebuf;
    he.h_aliases = list + 1;
    he.h_addrtype = AF_INET;
    he.h_length = 4;
    he.h_addr_list = list;
    return &he;
}

/* ── which destinations stay local ── */

static int is_loopback(const struct sockaddr *sa) {
    if (sa->sa_family == AF_INET) {
        uint32_t ip = ntohl(((const struct sockaddr_in *)sa)->sin_addr.s_addr);
        return (ip >> 24) == 127;
    }
    if (sa->sa_family == AF_INET6) {
        const struct in6_addr *a = &((const struct sockaddr_in6 *)sa)->sin6_addr;
        if (IN6_IS_ADDR_LOOPBACK(a)) return 1;
        if (IN6_IS_ADDR_V4MAPPED(a)) return a->s6_addr[12] == 127;
    }
    return 0;
}

static int port_of(const struct sockaddr *sa) {
    if (sa->sa_family == AF_INET) return ntohs(((const struct sockaddr_in *)sa)->sin_port);
    if (sa->sa_family == AF_INET6) return ntohs(((const struct sockaddr_in6 *)sa)->sin6_port);
    return -1;
}

static int sock_type(int fd) {
    int t = 0;
    socklen_t n = sizeof t;
    if (getsockopt(fd, SOL_SOCKET, SO_TYPE, &t, &n) != 0) return -1;
    return t;
}

static int udp_blocked(int fd, const struct sockaddr *sa) {
    if (!relay_port || !sa) return 0;
    if (sa->sa_family != AF_INET && sa->sa_family != AF_INET6) return 0;
    if (sock_type(fd) != SOCK_DGRAM) return 0;
    if (port_of(sa) == 53) return 1; /* dns must go through the proxy */
    return !is_loopback(sa);
}

/* ── socks5 to the relay ── */

static int write_all(int fd, const void *buf, size_t n) {
    const char *p = buf;
    while (n) {
        ssize_t w = send(fd, p, n, MSG_NOSIGNAL);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        p += w;
        n -= (size_t)w;
    }
    return 0;
}

static int read_all(int fd, void *buf, size_t n) {
    char *p = buf;
    while (n) {
        ssize_t r = recv(fd, p, n, 0);
        if (r == 0) {
            errno = ECONNRESET;
            return -1;
        }
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        p += r;
        n -= (size_t)r;
    }
    return 0;
}

static int socks5(int fd, const struct sockaddr *dst) {
    unsigned char buf[300];
    if (write_all(fd, "\x05\x01\x00", 3) || read_all(fd, buf, 2)) return -1;
    if (buf[0] != 5 || buf[1] != 0) return -1;

    size_t n = 0;
    buf[n++] = 5; buf[n++] = 1; buf[n++] = 0; /* ver, connect, reserved */
    int port = port_of(dst);
    const char *name = NULL;
    if (dst->sa_family == AF_INET) {
        const struct sockaddr_in *s = (const struct sockaddr_in *)dst;
        name = name_for(ntohl(s->sin_addr.s_addr));
        if (!name) {
            buf[n++] = 1;
            memcpy(buf + n, &s->sin_addr, 4);
            n += 4;
        }
    } else {
        const struct sockaddr_in6 *s = (const struct sockaddr_in6 *)dst;
        if (IN6_IS_ADDR_V4MAPPED(&s->sin6_addr)) {
            uint32_t v4;
            memcpy(&v4, s->sin6_addr.s6_addr + 12, 4);
            name = name_for(ntohl(v4));
        }
        if (!name) {
            buf[n++] = 4;
            memcpy(buf + n, &s->sin6_addr, 16);
            n += 16;
        }
    }
    if (name) {
        size_t len = strlen(name);
        if (len > 255) return -1;
        buf[n++] = 3;
        buf[n++] = (unsigned char)len;
        memcpy(buf + n, name, len);
        n += len;
    }
    buf[n++] = (unsigned char)(port >> 8);
    buf[n++] = (unsigned char)(port & 0xff);
    if (write_all(fd, buf, n) || read_all(fd, buf, 4)) return -1;
    if (buf[1] != 0) return -1;
    size_t rest = buf[3] == 1 ? 4 : buf[3] == 4 ? 16 : 0;
    if (buf[3] == 3) {
        if (read_all(fd, buf, 1)) return -1;
        rest = buf[0];
    }
    return read_all(fd, buf, rest + 2); /* bound address + port, unused */
}

int connect(int fd, const struct sockaddr *addr, socklen_t len) {
    if (!real_connect) init();
    if (!relay_port || !addr || (addr->sa_family != AF_INET && addr->sa_family != AF_INET6))
        return real_connect(fd, addr, len);
    int type = sock_type(fd);
    if (type == SOCK_DGRAM) {
        if (udp_blocked(fd, addr)) {
            errno = ENETUNREACH;
            return -1;
        }
        return real_connect(fd, addr, len);
    }
    if (type != SOCK_STREAM || is_loopback(addr)) return real_connect(fd, addr, len);

    /* connect this socket to the relay instead, blocking for the handshake */
    int flags = fcntl(fd, F_GETFL);
    if (flags >= 0 && (flags & O_NONBLOCK)) fcntl(fd, F_SETFL, flags & ~O_NONBLOCK);
    int rc;
    struct sockaddr_storage relay;
    memset(&relay, 0, sizeof relay);
    int family = 0;
    socklen_t flen = sizeof family;
    getsockopt(fd, SOL_SOCKET, SO_DOMAIN, &family, &flen);
    if (family == AF_INET6) {
        struct sockaddr_in6 *r = (struct sockaddr_in6 *)&relay;
        r->sin6_family = AF_INET6;
        r->sin6_port = htons((uint16_t)relay_port);
        inet_pton(AF_INET6, "::ffff:127.0.0.1", &r->sin6_addr);
        rc = real_connect(fd, (struct sockaddr *)r, sizeof *r);
    } else {
        struct sockaddr_in *r = (struct sockaddr_in *)&relay;
        r->sin_family = AF_INET;
        r->sin_port = htons((uint16_t)relay_port);
        r->sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        rc = real_connect(fd, (struct sockaddr *)r, sizeof *r);
    }
    if (rc == 0 && socks5(fd, addr) != 0) {
        errno = ECONNREFUSED;
        rc = -1;
    }
    int saved = errno;
    if (flags >= 0 && (flags & O_NONBLOCK)) fcntl(fd, F_SETFL, flags);
    errno = saved;
    return rc;
}

ssize_t sendto(int fd, const void *buf, size_t n, int fl, const struct sockaddr *to, socklen_t tolen) {
    if (!real_sendto) init();
    if (udp_blocked(fd, to)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real_sendto(fd, buf, n, fl, to, tolen);
}

ssize_t sendmsg(int fd, const struct msghdr *msg, int fl) {
    if (!real_sendmsg) init();
    if (msg && udp_blocked(fd, (const struct sockaddr *)msg->msg_name)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real_sendmsg(fd, msg, fl);
}
