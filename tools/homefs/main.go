// SPDX-License-Identifier: GPL-3.0-or-later
// The broker passes a FUSE channel and app-authenticated control socket.
// No document path, file contents, or key goes through su's command line.
package main

import (
    "errors"
    "fmt"
    "io"
    "os"
    "runtime/debug"
    "time"

    "golang.org/x/sys/unix"
)

func receive(fd int) (*os.File, []byte, bool, error) {
    message := make([]byte, 33)
    rights := make([]byte, unix.CmsgSpace(4))
    timeout := unix.NsecToTimeval(int64(30*time.Second))
    if err := unix.SetsockoptTimeval(fd, unix.SOL_SOCKET, unix.SO_RCVTIMEO, &timeout); err != nil {
        return nil, nil, false, err
    }
    n, size, flags, _, err := unix.Recvmsg(fd, message, rights, unix.MSG_CMSG_CLOEXEC)
    if err != nil || n < 1 || message[0] > 1 || flags&unix.MSG_CTRUNC != 0 {
        return nil, nil, false, errors.New("invalid Home handshake")
    }
    control, err := unix.ParseSocketControlMessage(rights[:size])
    if err != nil || len(control) != 1 {
        return nil, nil, false, errors.New("Home descriptor required")
    }
    files, err := unix.ParseUnixRights(&control[0])
    if err != nil || len(files) != 1 {
        return nil, nil, false, errors.New("one Home descriptor required")
    }
    db := os.NewFile(uintptr(files[0]), "Home")
    for n < len(message) {
        got, err := unix.Read(fd, message[n:])
        if err != nil || got == 0 {
            db.Close()
            return nil, nil, false, io.ErrUnexpectedEOF
        }
        n += got
    }
    // Remove the time limit from the shared socket before returning to the broker.
    if err := unix.SetsockoptTimeval(fd, unix.SOL_SOCKET, unix.SO_RCVTIMEO, &unix.Timeval{}); err != nil {
        db.Close()
        return nil, nil, false, err
    }
    return db, message[1:], message[0]==1, nil
}

func run() error {
    if os.Geteuid() == 0 || os.Getuid() != os.Geteuid() || os.Getgid()!=os.Getegid() {
        return errors.New("unprivileged app identity required")
    }
    debug.SetMemoryLimit(96 << 20)
    debug.SetTraceback("none")
    _ = unix.Prctl(unix.PR_SET_DUMPABLE, 0, 0, 0, 0)
    db, key, create, err := receive(4)
    unix.Close(4)
    if err != nil { return err }
    volume, err := NewStore(db,key,create)
    if err != nil { return err }
    err = serve(3,volume)
    return errors.Join(err,volume.Close())
}

func main() {
    if run() != nil {
        fmt.Fprintln(os.Stderr, "Luminux could not open or synchronize Home.")
        os.Exit(1)
    }
}
