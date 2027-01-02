// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace luminux {

// One session-private peer. Only the bridge holds the Android socket. It
// grants a slot after the previous consumer has finished reading it, and
// checks our response before forwarding the corresponding damage mask.
class DirectFrames {
    static constexpr size_t slotBytes = 1920 * 1080 * 4;
    static constexpr size_t capacity = 2 * slotBytes;
    int listener=-1, peer=-1, granted=-1;
    unsigned expected=0;
    unsigned char *mapped=nullptr;
    using Clock = std::chrono::steady_clock;
    Clock::time_point checkMode{};
    bool returning=false, paused=false, retiring=false, redraw=false, wakeParent=false;

    bool receiveStorage() {
        char tag;
        iovec io{&tag,1};
        alignas(cmsghdr) char control[CMSG_SPACE(sizeof(int))]{};
        msghdr msg{};
        msg.msg_iov=&io;
        msg.msg_iovlen=1;
        msg.msg_control=control;
        msg.msg_controllen=sizeof(control);
        const auto n=recvmsg(peer,&msg,MSG_CMSG_CLOEXEC);
        if (n<0) return errno==EAGAIN || errno==EINTR;
        auto *c=CMSG_FIRSTHDR(&msg);
        if (!c || c->cmsg_level!=SOL_SOCKET || c->cmsg_type!=SCM_RIGHTS || c->cmsg_len<CMSG_LEN(sizeof(int)))
            return false;
        // CMSG_SPACE for one int can fit two. Close every delivered fd.
        const size_t count=(c->cmsg_len-CMSG_LEN(0))/sizeof(int);
        auto *fds=reinterpret_cast<int *>(CMSG_DATA(c));
        struct stat st{};
        const int seals=fcntl(fds[0],F_GET_SEALS);
        void *ptr=MAP_FAILED;
        if (n==1 && tag=='F' && !(msg.msg_flags&(MSG_TRUNC|MSG_CTRUNC)) && count==1 &&
            seals>=0 && (seals&F_SEAL_SHRINK) && (seals&F_SEAL_GROW) &&
            fstat(fds[0],&st)==0 && S_ISREG(st.st_mode) && st.st_size==capacity)
            ptr=mmap(nullptr,capacity,PROT_WRITE,MAP_SHARED,fds[0],0);
        for (size_t i=0;i<count;++i) close(fds[i]);
        if (ptr==MAP_FAILED) return false;
        mapped=static_cast<unsigned char *>(ptr);
        return send(peer,"A",1,MSG_NOSIGNAL)==1;
    }

public:
    void offer() {
        const char *enabled=std::getenv("LUMINUX_CUTEFISH_DIRECT");
        if (!enabled || std::strcmp(enabled,"1")) return;
        sockaddr_un addr{};
        addr.sun_family=AF_UNIX;
        std::strcpy(addr.sun_path,"/tmp/cutefish.frames");
        listener=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
        if (listener>=0 && (bind(listener,reinterpret_cast<sockaddr *>(&addr),sizeof(addr)) || listen(listener,1)))
            closePeer();
    }
    bool active() const { return mapped && !paused; }
    unsigned nextSlot() const { return expected; }
    int slot() const { return granted; }
    unsigned char *data() const { return mapped+slotBytes*granted; }
    bool resumeParent() const { return returning; }
    bool forceRedraw() const { return redraw; }

    void closePeer() {
        if (listener>=0) close(listener);
        if (peer>=0) close(peer);
        if (mapped) munmap(mapped,capacity);
        listener=peer=granted=-1;
        mapped=nullptr;
        returning=paused=retiring=redraw=wakeParent=false;
    }

    // Called only after the complete parent frame has been committed. An
    // ordered pause relinquishes all credits but keeps the authenticated
    // peer, so restoring the original mode needs no new fd or listener.
    void parentCommitted() {
        if (!returning) return;
        granted=-1;
        if (retiring || send(peer,"S",1,MSG_NOSIGNAL)!=1) {
            closePeer();
            return;
        }
        returning=false;
        paused=true;
        wakeParent=true;
    }

    // Called on the compositor clock. Never block the event loop on a
    // reader, including when the Android viewer is paused or reconnecting.
    void update(bool differentSize) {
        redraw=false;
        if (listener>=0) {
            peer=accept4(listener,nullptr,nullptr,SOCK_NONBLOCK|SOCK_CLOEXEC);
            if (peer<0) return;
            close(listener);
            listener=-1;
        }
        if (peer<0 || returning) return;
        if (!mapped && !receiveStorage()) { closePeer(); return; }
        if (!mapped) return;
        auto now=Clock::now();
        if (paused && wakeParent && !differentSize && now>=checkMode) {
            checkMode=now+std::chrono::milliseconds(250);
            if (access("/tmp/cutefish.scaled",F_OK)<0 && errno==ENOENT) {
                // Wake a copy-with-damage still waiting on an idle desktop.
                redraw=true;
                wakeParent=false;
            }
        }
        if (!paused && (differentSize || now>=checkMode)) {
            checkMode=now+std::chrono::milliseconds(250);
            if (differentSize || access("/tmp/cutefish.scaled",F_OK)==0) {
                // The host must submit a complete resized parent before
                // rearming the broker's capture.
                returning=true;
                return;
            }
        }
        char code;
        auto n=recv(peer,&code,1,MSG_TRUNC);
        if (n<0 && (errno==EAGAIN || errno==EINTR)) return;
        // The bridge half-closes on a stalled redraw. As on resize, first
        // commit a full parent surface and only then return the mapping.
        if (n==0) {
            if (paused) { closePeer(); return; }
            returning=retiring=true;
            return;
        }
        if (paused && n==1) {
            // Discard grants or probes which crossed our pause. Only the
            // broker knows the new parity after the parent used both slots.
            if (code=='P' || code=='0' || code=='1') return;
            if (code!='a' && code!='b') { closePeer(); return; }
            paused=false;
            if (differentSize || access("/tmp/cutefish.scaled",F_OK)==0) {
                returning=true;
                return;
            }
            expected=unsigned(code-'a');
            granted=int(expected);
            redraw=true;
            return;
        }
        if (n==1 && code=='P') {
            // A completed frame can cross the probe in transit. A later
            // grant always follows the probe on this ordered socket.
            redraw=granted>=0;
            return;
        }
        if (n!=1 || granted>=0 || code!='0'+int(expected)) { closePeer(); return; }
        granted=int(expected);
    }

    bool submit(unsigned x,unsigned y,unsigned w,unsigned h,uint32_t readUs) {
        uint32_t record[]={expected,x,y,w,h,readUs};
        if (send(peer,record,sizeof(record),MSG_NOSIGNAL)!=sizeof(record)) return false;
        expected^=1;
        granted=-1;
        return true;
    }
};
}
