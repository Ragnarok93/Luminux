// SPDX-License-Identifier: GPL-3.0-or-later

package main

import (
	"context"
	"fmt"
	"os"
	"syscall"
	"time"

	"github.com/hanwen/go-fuse/v2/fs"
	"github.com/hanwen/go-fuse/v2/fuse"
)

// The helper mounts a fresh /dev/fuse in the guest namespace and drops
// privileges before starting the server. Never accept a host mount path or
// use a guest filename as a host path. All requests use stable Store IDs.
func newHomeServer(fuseFD int, store *Store, session bool) (*fuse.Server, error) {
	if fuseFD < 3 || os.Geteuid() == 0 {
		return nil, syscall.EPERM
	}
	raw, opts := homeFilesystem(store, session)
	return fuse.NewServer(raw, fmt.Sprintf("/dev/fd/%d", fuseFD), opts)
}

func homeFilesystem(store *Store, session bool) (fuse.RawFileSystem, *fuse.MountOptions) {
	// Stream offline copies and readback through the daemon without another
	// page cache above the Android document. Live guests need cached I/O
	// for executable mappings and browser databases.
	var openFlags uint32 = fuse.FOPEN_DIRECT_IO
	if session {
		openFlags = fuse.FOPEN_KEEP_CACHE
	}
	// Leave flock and fcntl locking to the kernel on this private mount.
	timeout := time.Second
	opts := &fs.Options{
		RootStableAttr:  &fs.StableAttr{Ino: 1},
		NullPermissions: true,
		AttrTimeout:     &timeout,
		EntryTimeout:    &timeout,
		MountOptions: fuse.MountOptions{
			Name:               "luminux-home",
			MaxWrite:           128 << 10,
			MaxBackground:      12,
			DisableXAttrs:      true,
			DisableReadDirPlus: true,
		},
	}
	return fs.NewNodeFS(&homeNode{store: store, openFlags: openFlags}, opts), &opts.MountOptions
}

type homeNode struct {
	fs.Inode
	store     *Store
	openFlags uint32
}

func (n *homeNode) ino() uint64 { return n.StableAttr().Ino }

func homeAttr(a Attr, out *fuse.Attr) {
	out.Ino = a.Ino
	out.Mode = a.Mode &^ (syscall.S_ISUID | syscall.S_ISGID)
	out.Nlink = a.Nlink
	out.Uid = uint32(os.Geteuid())
	out.Gid = uint32(os.Getegid())
	out.Size = a.Size
	out.Blksize = 4096
	out.Blocks = (a.Size + 511) / 512
	at, mt, ct := time.Unix(0, a.Atime), time.Unix(0, a.Mtime), time.Unix(0, a.Ctime)
	out.SetTimes(&at, &mt, &ct)
}

func (n *homeNode) entry(ctx context.Context, out *fuse.EntryOut, a Attr) *fs.Inode {
	homeAttr(a, &out.Attr)
	id := fs.StableAttr{Ino: a.Ino, Mode: a.Mode & syscall.S_IFMT}
	return n.NewInode(ctx, &homeNode{store: n.store, openFlags: n.openFlags}, id)
}

func (n *homeNode) Getattr(ctx context.Context, f fs.FileHandle, out *fuse.AttrOut) syscall.Errno {
	a, err := n.store.Get(n.ino())
	if err == 0 {
		homeAttr(a, &out.Attr)
	}
	return err
}

func (n *homeNode) Setattr(ctx context.Context, f fs.FileHandle, in *fuse.SetAttrIn, out *fuse.AttrOut) syscall.Errno {
	// The guest runs as the app. Ownership cannot be reassigned to a
	// different Android identity, even by an imported guest program.
	if uid, ok := in.GetUID(); ok && uid != uint32(os.Geteuid()) {
		return syscall.EPERM
	}
	if gid, ok := in.GetGID(); ok && gid != uint32(os.Getegid()) {
		return syscall.EPERM
	}
	var mode *uint32
	var size *uint64
	var atime, mtime *int64
	if m, ok := in.GetMode(); ok {
		m &= 01777
		mode = &m
	}
	if s, ok := in.GetSize(); ok {
		size = &s
	}
	if t, ok := in.GetATime(); ok {
		ns := t.UnixNano()
		atime = &ns
	}
	if t, ok := in.GetMTime(); ok {
		ns := t.UnixNano()
		mtime = &ns
	}
	a, err := n.store.Set(n.ino(), mode, size, atime, mtime)
	if err == 0 {
		homeAttr(a, &out.Attr)
	}
	return err
}

func (n *homeNode) Statfs(ctx context.Context, out *fuse.StatfsOut) syscall.Errno {
	available, total := n.store.Space()
	if total == 0 {
		return syscall.EIO
	}
	out.Bsize, out.Frsize, out.NameLen = 4096, 4096, 255
	out.Blocks = total / 4096
	out.Bavail = available / 4096
	out.Bfree = out.Bavail
	return 0
}

func (n *homeNode) Lookup(ctx context.Context, name string, out *fuse.EntryOut) (*fs.Inode, syscall.Errno) {
	a, err := n.store.Lookup(n.ino(), name)
	if err != 0 {
		return nil, err
	}
	return n.entry(ctx, out, a), 0
}

func (n *homeNode) Readdir(ctx context.Context) (fs.DirStream, syscall.Errno) {
	items, err := n.store.List(n.ino())
	if err != 0 {
		return nil, err
	}
	entries := make([]fuse.DirEntry, 0, len(items)+2)
	parent := n.ino()
	if _, p := n.Parent(); p != nil {
		parent = p.StableAttr().Ino
	}
	entries = append(entries, fuse.DirEntry{Name: ".", Ino: n.ino(), Mode: syscall.S_IFDIR},
		fuse.DirEntry{Name: "..", Ino: parent, Mode: syscall.S_IFDIR})
	for _, item := range items {
		entries = append(entries, fuse.DirEntry{Name: item.Name, Ino: item.Attr.Ino, Mode: item.Attr.Mode & syscall.S_IFMT})
	}
	return fs.NewListDirStream(entries), 0
}

func (n *homeNode) Mkdir(ctx context.Context, name string, mode uint32, out *fuse.EntryOut) (*fs.Inode, syscall.Errno) {
	a, err := n.store.Create(n.ino(), name, syscall.S_IFDIR|(mode&01777), "")
	if err != 0 {
		return nil, err
	}
	return n.entry(ctx, out, a), 0
}

func (n *homeNode) Mknod(ctx context.Context, name string, mode, dev uint32, out *fuse.EntryOut) (*fs.Inode, syscall.Errno) {
	kind := mode & syscall.S_IFMT
	switch kind {
	case 0:
		kind = syscall.S_IFREG
	case syscall.S_IFREG, syscall.S_IFIFO, syscall.S_IFSOCK:
		// Linux handles data I/O for local sockets and named pipes.
	default:
		return nil, syscall.EPERM
	}
	a, err := n.store.Create(n.ino(), name, kind|(mode&0777), "")
	if err != 0 {
		return nil, err
	}
	return n.entry(ctx, out, a), 0
}

func (n *homeNode) Symlink(ctx context.Context, target, name string, out *fuse.EntryOut) (*fs.Inode, syscall.Errno) {
	a, err := n.store.Create(n.ino(), name, syscall.S_IFLNK|0777, target)
	if err != 0 {
		return nil, err
	}
	return n.entry(ctx, out, a), 0
}

func (n *homeNode) Readlink(ctx context.Context) ([]byte, syscall.Errno) {
	target, err := n.store.Readlink(n.ino())
	return []byte(target), err
}

func (n *homeNode) Link(ctx context.Context, target fs.InodeEmbedder, name string, out *fuse.EntryOut) (*fs.Inode, syscall.Errno) {
	other, ok := target.(*homeNode)
	if !ok || n.store != other.store {
		return nil, syscall.EXDEV
	}
	a, err := n.store.Link(n.ino(), name, other.ino())
	if err != 0 {
		return nil, err
	}
	homeAttr(a, &out.Attr)
	return &other.Inode, 0
}

func (n *homeNode) Unlink(ctx context.Context, name string) syscall.Errno {
	return n.store.Remove(n.ino(), name, false)
}

func (n *homeNode) Rmdir(ctx context.Context, name string) syscall.Errno {
	return n.store.Remove(n.ino(), name, true)
}

func (n *homeNode) Rename(ctx context.Context, name string, newParent fs.InodeEmbedder, newName string, flags uint32) syscall.Errno {
	parent, ok := newParent.(*homeNode)
	if !ok || n.store != parent.store {
		return syscall.EXDEV
	}
	return n.store.Rename(n.ino(), name, parent.ino(), newName, flags)
}

// A non-nil handle makes the bridge deliver one Release after all reads,
// writes and mapped references have finished, even if the name is gone.
type homeHandle struct{}

func (n *homeNode) Create(ctx context.Context, name string, flags, mode uint32, out *fuse.EntryOut) (*fs.Inode, fs.FileHandle, uint32, syscall.Errno) {
	a, err := n.store.Create(n.ino(), name, syscall.S_IFREG|(mode&0777), "")
	if err != 0 {
		return nil, nil, 0, err
	}
	if err = n.store.Open(a.Ino); err != 0 {
		return nil, nil, 0, err
	}
	return n.entry(ctx, out, a), &homeHandle{}, n.openFlags, 0
}

func (n *homeNode) Open(ctx context.Context, flags uint32) (fs.FileHandle, uint32, syscall.Errno) {
	if err := n.store.Open(n.ino()); err != 0 {
		return nil, 0, err
	}
	return &homeHandle{}, n.openFlags, 0
}

func (n *homeNode) Release(ctx context.Context, f fs.FileHandle) syscall.Errno {
	n.store.Release(n.ino())
	return 0
}

func (n *homeNode) Read(ctx context.Context, f fs.FileHandle, dest []byte, off int64) (fuse.ReadResult, syscall.Errno) {
	if off < 0 {
		return nil, syscall.EINVAL
	}
	count, err := n.store.Read(n.ino(), uint64(off), dest)
	if err != 0 {
		return nil, err
	}
	return fuse.ReadResultData(dest[:count]), 0
}

func (n *homeNode) Write(ctx context.Context, f fs.FileHandle, src []byte, off int64) (uint32, syscall.Errno) {
	if off < 0 {
		return 0, syscall.EINVAL
	}
	count, err := n.store.Write(n.ino(), uint64(off), src)
	return uint32(count), err
}

// go-fuse routes both file and directory fsync requests here.
func (n *homeNode) Fsync(ctx context.Context, f fs.FileHandle, flags uint32) syscall.Errno {
	return n.store.Sync()
}
