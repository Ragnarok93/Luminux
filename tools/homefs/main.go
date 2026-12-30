// SPDX-License-Identifier: GPL-3.0-or-later
// The broker passes a FUSE channel and app-authenticated control socket.
// No document path, file contents, or key goes through su's command line.
package main

import (
    "crypto/hmac"
    "errors"
    "fmt"
    "io"
    "os"
    "runtime/debug"
    "time"

    bolterr "go.etcd.io/bbolt/errors"
    "golang.org/x/sys/unix"
)

func receive(fd int, wait time.Duration) (*os.File, []byte, bool, error) {
    message := make([]byte, 33)
    rights := make([]byte, unix.CmsgSpace(4))
    deadline := time.Now().Add(wait)
    setDeadline := func() error {
        left := time.Until(deadline)
        if left <= 0 { return unix.ETIMEDOUT }
        timeout := unix.NsecToTimeval(int64(left))
        return unix.SetsockoptTimeval(fd, unix.SOL_SOCKET, unix.SO_RCVTIMEO, &timeout)
    }
    if err := setDeadline(); err != nil {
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
        if err := setDeadline(); err != nil {
            db.Close()
            return nil, nil, false, err
        }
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

func sendStatus(fd int, code byte) error {
    for {
        n, err := unix.SendmsgN(fd, []byte{code}, nil, nil, unix.MSG_NOSIGNAL)
        if err == unix.EINTR { continue }
        if err != nil { return err }
        if n != 1 { return io.ErrShortWrite }
        return nil
    }
}

// Only bounded status codes leave this process. In particular no document
// names, keys, mount paths or database diagnostics go to the terminal.
func openStatus(err error) byte {
    switch {
    case errors.Is(err, bolterr.ErrTimeout):
        return 'B'
    case errors.Is(err, errInvalidHome), errors.Is(err, bolterr.ErrInvalid),
         errors.Is(err, bolterr.ErrVersionMismatch), errors.Is(err, bolterr.ErrChecksum):
        return 'V'
    default:
        return 'I'
    }
}

func openVolume(control int, session bool) (*Store, error) {
    db, key, create, err := receive(control,5*time.Second)
    if err != nil { return nil, err }
    defer clear(key)
    if session && create {
        db.Close()
        return nil, errInvalidHome
    }
    volume, err := NewStore(db,key,create)
    if err == nil && create {
        // This disconnected staging volume has no readers outside the move.
        // Its original source remains authoritative until Android reopens and
        // verifies it. Never relax durability on a published volume.
        volume.db.NoSync = true
    }
    if err == nil || !session || create || openStatus(err) == 'V' {
        return volume, err
    }
    // Android may still be switching USB volumes after a reconnect. Ask
    // for a new document description only before publishing the mount.
    // Never replace an active mapping or retry a creation or migration.
    if sendErr := sendStatus(control,openStatus(err)); sendErr != nil {
        return nil, err
    }
    fresh, again, initialize, err := receive(control,4*time.Second)
    if err != nil { return nil, err }
    defer clear(again)
    if initialize || !hmac.Equal(key,again) {
        fresh.Close()
        return nil, errInvalidHome
    }
    return NewStore(fresh,key,false)
}

func run() error {
    if os.Geteuid() == 0 || os.Getuid() != os.Geteuid() || os.Getgid()!=os.Getegid() ||
        len(os.Args) != 2 || (os.Args[1] != "session" && os.Args[1] != "move") {
        return errors.New("unprivileged app identity required")
    }
    debug.SetMemoryLimit(96 << 20)
    debug.SetTraceback("none")
    _ = unix.Prctl(unix.PR_SET_DUMPABLE, 0, 0, 0, 0)
    const fuseFD, control, gate = 3, 4, 5
    session := os.Args[1] == "session"
    volume, err := openVolume(control,session)
    if err != nil {
        _ = sendStatus(control,openStatus(err))
        unix.Close(control)
        unix.Close(gate)
        return err
    }
    // Opening the encrypted document alone is not enough. NewServer also
    // exchanges FUSE_INIT with the kernel. Do that before the first lookup.
    server, err := newHomeServer(fuseFD,volume,session)
    if err != nil {
        // No further descriptor will be read. Do not ask for an I/O retry.
        _ = sendStatus(control,'F')
        unix.Close(control)
        unix.Close(gate)
        return errors.Join(err,volume.Close())
    }
    err = sendStatus(gate,'R')
    unix.Close(gate)
    if !session {
        // For migrations the broker owns the existing Q/D exchange.
        unix.Close(control)
    }
    if err == nil {
        server.Serve()
        if syncErr := volume.Sync(); syncErr != 0 { err = syncErr }
    }
    err = errors.Join(err,volume.Close())
    if session {
        // Serve drains FUSE. Close syncs and unlocks the document. Only
        // then may Android drop its provider lease and offer safe removal.
        status := byte('D')
        if err != nil { status = 'F' }
        err = errors.Join(err,sendStatus(control,status))
        unix.Close(control)
    }
    return err
}

func main() {
    if run() != nil {
        fmt.Fprintln(os.Stderr, "Luminux could not open or synchronize Home.")
        os.Exit(1)
    }
}
