// SPDX-License-Identifier: GPL-3.0-or-later
#include "cutefish-direct.h"
#include <cassert>
#include <cstdio>

int main() {
    assert(setenv("LUMINUX_CUTEFISH_DIRECT","1",1)==0);
    luminux::DirectFrames frames;
    frames.offer();
    sockaddr_un addr{};
    addr.sun_family=AF_UNIX;
    std::strcpy(addr.sun_path,"/tmp/cutefish.frames");
    const int peer=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
    assert(peer>=0 && connect(peer,reinterpret_cast<sockaddr *>(&addr),sizeof(addr))==0);
    const int fd=memfd_create("test",MFD_ALLOW_SEALING);
    assert(fd>=0 && ftruncate(fd,2*1920*1080*4)==0);
    assert(fcntl(fd,F_ADD_SEALS,F_SEAL_SHRINK|F_SEAL_GROW)==0);
    char tag='F';
    iovec io{&tag,1};
    alignas(cmsghdr) char control[CMSG_SPACE(sizeof(int))]{};
    msghdr msg{};
    msg.msg_iov=&io;
    msg.msg_iovlen=1;
    msg.msg_control=control;
    msg.msg_controllen=sizeof(control);
    auto *c=CMSG_FIRSTHDR(&msg);
    c->cmsg_level=SOL_SOCKET;
    c->cmsg_type=SCM_RIGHTS;
    c->cmsg_len=CMSG_LEN(sizeof(int));
    std::memcpy(CMSG_DATA(c),&fd,sizeof(fd));
    assert(sendmsg(peer,&msg,0)==1);
    frames.update(false);
    assert(recv(peer,&tag,1,0)==1 && tag=='A' && frames.active());
    auto command=[&](char code) {
        assert(send(peer,&code,1,0)==1);
        frames.update(false);
    };
    command('0');
    command('P');
    assert(frames.forceRedraw() && frames.slot()==0);
    frames.update(false);
    assert(!frames.forceRedraw() && !frames.resumeParent() && frames.slot()==0);
    assert(frames.submit(0,0,1280,720,60));
    uint32_t record[6];
    assert(recv(peer,record,sizeof(record),0)==sizeof(record) && record[0]==0);
    // A delayed probe must not consume the next grant or produce a frame.
    command('P');
    assert(!frames.forceRedraw() && frames.slot()==-1);
    command('1');
    assert(frames.slot()==1 && !frames.forceRedraw());
    // The parent can consume an odd number of frames at another size.
    // A probe which crossed the pause cannot grant a slot after handoff.
    frames.update(true);
    assert(frames.active() && frames.resumeParent());
    assert(recv(peer,&tag,1,0)<0 && errno==EAGAIN);
    frames.parentCommitted();
    assert(recv(peer,&tag,1,0)==1 && tag=='S' && !frames.active());
    command('P');
    assert(!frames.active() && frames.slot()<0);
    command('a');
    assert(frames.active() && frames.forceRedraw() && frames.slot()==0);
    assert(frames.submit(0,0,1280,720,60));
    assert(recv(peer,record,sizeof(record),0)==sizeof(record) && record[0]==0);
    // A second resize can arrive while the resume grant is in flight.
    frames.update(true);
    frames.parentCommitted();
    assert(recv(peer,&tag,1,0)==1 && tag=='S');
    assert(send(peer,"a",1,MSG_NOSIGNAL)==1);
    frames.update(true);
    assert(frames.resumeParent() && frames.slot()<0);
    frames.parentCommitted();
    assert(recv(peer,&tag,1,0)==1 && tag=='S');
    command('b');
    assert(frames.active() && frames.forceRedraw() && frames.slot()==1);
    assert(shutdown(peer,SHUT_WR)==0);
    frames.update(false);
    assert(frames.resumeParent() && frames.active());
    assert(recv(peer,&tag,1,0)<0 && errno==EAGAIN);
    frames.parentCommitted();
    assert(recv(peer,&tag,1,0)==0 && !frames.active());
    close(fd);
    close(peer);
    assert(unlink(addr.sun_path)==0);
    puts("Verified direct redraw, crossed probe, resize recovery and ordered parent handoff");
}
