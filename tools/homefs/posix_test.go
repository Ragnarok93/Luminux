// SPDX-License-Identifier: GPL-3.0-or-later

package main

import (
	"bytes"
	"os"
	"syscall"
	"testing"

	"github.com/hanwen/go-fuse/v2/fuse"
)

// Exercise the same go-fuse dispatch table as the kernel. This also runs
// on builders that cannot mount FUSE or enter a private mount namespace.
func testHomeFS(t *testing.T, session bool) fuse.RawFileSystem {
	t.Helper()
	f, err := os.CreateTemp(t.TempDir(), "Home")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { f.Close() })
	s, err := NewStore(f, make([]byte, 32), true)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := s.Close(); err != nil {
			t.Error(err)
		}
	})
	raw, _ := homeFilesystem(s, session)
	return raw
}

func posixOK(t *testing.T, status fuse.Status) {
	t.Helper()
	if status != fuse.OK {
		t.Fatalf("unexpected FUSE status %v", status)
	}
}

func TestFuseFileCachePolicy(t *testing.T) {
	for _, tc := range []struct {
		name    string
		session bool
		want    uint32
	}{
		{"move", false, fuse.FOPEN_DIRECT_IO},
		{"session", true, fuse.FOPEN_KEEP_CACHE},
	} {
		t.Run(tc.name, func(t *testing.T) {
			raw := testHomeFS(t, tc.session)
			root := fuse.InHeader{NodeId: 1}
			var folder fuse.EntryOut
			posixOK(t, raw.Mkdir(nil, &fuse.MkdirIn{InHeader: root, Mode: 0700}, "files", &folder))
			dir := fuse.InHeader{NodeId: folder.NodeId}
			var created fuse.CreateOut
			posixOK(t, raw.Create(nil, &fuse.CreateIn{InHeader: dir, Mode: 0600, Flags: syscall.O_WRONLY}, "copy", &created))
			file := fuse.InHeader{NodeId: created.NodeId}
			raw.Release(nil, &fuse.ReleaseIn{InHeader: file, Fh: created.Fh})
			var opened fuse.OpenOut
			posixOK(t, raw.Open(nil, &fuse.OpenIn{InHeader: file, Flags: syscall.O_RDONLY}, &opened))
			raw.Release(nil, &fuse.ReleaseIn{InHeader: file, Fh: opened.Fh})
			if created.OpenFlags != tc.want || opened.OpenFlags != tc.want {
				t.Fatalf("create flags %#x, open flags %#x, want %#x", created.OpenFlags, opened.OpenFlags, tc.want)
			}
		})
	}
}

func TestFuseOpenLinksAndAtomicReplace(t *testing.T) {
	raw := testHomeFS(t, true)
	root := fuse.InHeader{NodeId: 1}
	create := func(name string, data []byte) fuse.CreateOut {
		t.Helper()
		var out fuse.CreateOut
		posixOK(t, raw.Create(nil, &fuse.CreateIn{InHeader: root, Mode: 0600, Flags: syscall.O_RDWR}, name, &out))
		if out.Fh == 0 || out.OpenFlags&fuse.FOPEN_DIRECT_IO != 0 {
			t.Fatal("missing open reference or page cache disabled")
		}
		write := fuse.WriteIn{InHeader: fuse.InHeader{NodeId: out.NodeId}, Fh: out.Fh, Size: uint32(len(data))}
		size, status := raw.Write(nil, &write, data)
		posixOK(t, status)
		if int(size) != len(data) {
			t.Fatal("incomplete write")
		}
		posixOK(t, raw.Fsync(nil, &fuse.FsyncIn{InHeader: write.InHeader, Fh: out.Fh}))
		return out
	}
	readAndRelease := func(o fuse.CreateOut, want string) {
		t.Helper()
		h := fuse.InHeader{NodeId: o.NodeId}
		buf := make([]byte, 1024)
		result, status := raw.Read(nil, &fuse.ReadIn{InHeader: h, Fh: o.Fh, Size: uint32(len(buf))}, buf)
		posixOK(t, status)
		defer result.Done()
		data, status := result.Bytes(buf)
		posixOK(t, status)
		if string(data) != want {
			t.Fatalf("got %q, want %q", data, want)
		}
		raw.Release(nil, &fuse.ReleaseIn{InHeader: h, Fh: o.Fh})
	}

	old := create("settings", []byte("old"))
	next := create(".tmp", []byte("new"))
	var alias fuse.EntryOut
	posixOK(t, raw.Link(nil, &fuse.LinkIn{InHeader: root, Oldnodeid: old.NodeId}, "alias", &alias))
	if alias.Ino != old.Ino || alias.NodeId != old.NodeId || alias.Nlink != 2 {
		t.Fatal("hard links must have one kernel node")
	}
	move := fuse.RenameIn{InHeader: root, Newdir: 1}
	posixOK(t, raw.Rename(nil, &move, ".tmp", "settings"))
	var active fuse.EntryOut
	posixOK(t, raw.Lookup(nil, &root, "settings", &active))
	if active.Ino != next.Ino || active.NodeId != next.NodeId {
		t.Fatal("rename lost the replacement")
	}
	posixOK(t, raw.Unlink(nil, &root, "alias"))
	posixOK(t, raw.Unlink(nil, &root, "settings"))
	readAndRelease(old, "old")
	readAndRelease(next, "new")
	if status := raw.Lookup(nil, &root, "settings", &active); status != fuse.ENOENT {
		t.Fatalf("unexpected lookup after unlink: %v", status)
	}
}

func TestFuseModesTimesLinksAndListing(t *testing.T) {
	raw := testHomeFS(t, true)
	root := fuse.InHeader{NodeId: 1}
	var info fuse.AttrOut
	posixOK(t, raw.GetAttr(nil, &fuse.GetAttrIn{InHeader: root}, &info))
	if info.Ino != 1 || !info.IsDir() || info.Uid != uint32(os.Geteuid()) || info.Gid != uint32(os.Getegid()) {
		t.Fatal("wrong Home mount identity")
	}
	var folder fuse.EntryOut
	posixOK(t, raw.Mkdir(nil, &fuse.MkdirIn{InHeader: root, Mode: 0700}, "prefix", &folder))
	dir := fuse.InHeader{NodeId: folder.NodeId}
	var link fuse.EntryOut
	posixOK(t, raw.Symlink(nil, &dir, "/", "z:", &link))
	got, status := raw.Readlink(nil, &fuse.InHeader{NodeId: link.NodeId})
	posixOK(t, status)
	if string(got) != "/" || !link.IsSymlink() {
		t.Fatal("Wine symlink was not preserved")
	}
	var opened fuse.OpenOut
	posixOK(t, raw.OpenDir(nil, &fuse.OpenIn{InHeader: dir}, &opened))
	buf := make([]byte, 4096)
	entries := fuse.NewDirEntryList(buf, 0)
	posixOK(t, raw.ReadDir(nil, &fuse.ReadIn{InHeader: dir, Fh: opened.Fh, Size: uint32(len(buf))}, entries))
	if entries.Offset != 3 || !bytes.Contains(buf, []byte("z:")) {
		t.Fatal("incomplete directory listing")
	}
	posixOK(t, raw.FsyncDir(nil, &fuse.FsyncIn{InHeader: dir, Fh: opened.Fh}))
	raw.ReleaseDir(&fuse.ReleaseIn{InHeader: dir, Fh: opened.Fh})
	posixOK(t, raw.Unlink(nil, &dir, "z:"))
	posixOK(t, raw.Rmdir(nil, &root, "prefix"))

	var file fuse.EntryOut
	posixOK(t, raw.Mknod(nil, &fuse.MknodIn{InHeader: root, Mode: syscall.S_IFREG | 0600}, "run", &file))
	h := fuse.InHeader{NodeId: file.NodeId}
	var set fuse.SetAttrIn
	set.InHeader = h
	set.Valid = fuse.FATTR_SIZE | fuse.FATTR_MODE | fuse.FATTR_MTIME
	set.Size, set.Mode, set.Mtime, set.Mtimensec = 42, 06700, 12345, 678
	posixOK(t, raw.SetAttr(nil, &set, &info))
	if info.Size != 42 || info.Mode != syscall.S_IFREG|0700 || info.Mtime != 12345 || info.Mtimensec != 678 {
		t.Fatalf("wrong attributes after truncate, chmod and utime: %+v", info.Attr)
	}
	set.Valid = fuse.FATTR_UID
	set.Uid = uint32(os.Geteuid()) + 1
	if raw.SetAttr(nil, &set, &info) != fuse.Status(syscall.EPERM) {
		t.Fatal("changed Android owner")
	}
}

func TestFuseSpecialFilePolicy(t *testing.T) {
	raw := testHomeFS(t, true)
	root := fuse.InHeader{NodeId: 1}
	for _, kind := range []uint32{syscall.S_IFSOCK, syscall.S_IFIFO, syscall.S_IFCHR, syscall.S_IFBLK} {
		var entry fuse.EntryOut
		rc := raw.Mknod(nil, &fuse.MknodIn{InHeader: root, Mode: kind | 0600}, "ipc", &entry)
		if kind == syscall.S_IFCHR || kind == syscall.S_IFBLK {
			if rc != fuse.Status(syscall.EPERM) {
				t.Fatalf("device node accepted: %o", kind)
			}
			continue
		}
		posixOK(t, rc)
		if entry.Mode&syscall.S_IFMT != kind {
			t.Fatalf("wrong file type: %o", entry.Mode)
		}
		posixOK(t, raw.Unlink(nil, &root, "ipc"))
	}
}
