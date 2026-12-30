// SPDX-License-Identifier: GPL-3.0-or-later
package main

import (
	"bytes"
	"os"
	"path/filepath"
	"sync"
	"syscall"
	"testing"
	"time"

	bolt "go.etcd.io/bbolt"
	"golang.org/x/sys/unix"
)

func testVolume(t *testing.T, file string, create bool) *Store {
	t.Helper()
	flags := os.O_RDWR
	if create {
		flags |= os.O_CREATE | os.O_EXCL
	}
	fd, err := os.OpenFile(file, flags, 0600)
	if err != nil {
		t.Fatal(err)
	}
	s, err := NewStore(fd, bytes.Repeat([]byte{42}, 32), create)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := s.Close(); err != nil {
			t.Error(err)
		}
	})
	return s
}

func expectOK(t *testing.T, err syscall.Errno) {
	t.Helper()
	if err != 0 {
		t.Fatal(err)
	}
}

func testCreate(t *testing.T, s *Store, parent uint64, name string, kind uint32) uint64 {
	t.Helper()
	a, e := s.Create(parent, name, kind|0700, "")
	expectOK(t, e)
	return a.Ino
}

func testWrite(t *testing.T, s *Store, ino, off uint64, src []byte) {
	t.Helper()
	n, err := s.Write(ino, off, src)
	if err != 0 || n != len(src) {
		t.Fatalf("write %d of %d: %v", n, len(src), err)
	}
}

func testRead(t *testing.T, s *Store, ino, off uint64, expected []byte) {
	t.Helper()
	buf := bytes.Repeat([]byte{0xad}, len(expected))
	n, err := s.Read(ino, off, buf)
	if err != 0 || n != len(expected) || !bytes.Equal(expected, buf) {
		t.Fatalf("read %d at %d, expected %d, matching=%v: %v", n, off, len(expected), bytes.Equal(expected, buf), err)
	}
}

func TestHomeVolumeDescriptorAndConfidentiality(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "usb")
	s := testVolume(t, path, true)
	secretName := ".private-Λ-browser-storage"
	content := []byte("A confidential file stored on removable media")
	target := "/a/secret/absolute/symlink"
	id := testCreate(t, s, 1, secretName, syscall.S_IFREG)
	testWrite(t, s, id, 0, content)
	link, e := s.Create(1, "link", syscall.S_IFLNK|0777, target)
	expectOK(t, e)
	expectOK(t, s.Sync())
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != 1 {
		t.Fatal("unexpected sidecars")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range [][]byte{[]byte(secretName), content, []byte(target), bytes.Repeat([]byte{42}, 32)} {
		if bytes.Contains(raw, secret) {
			t.Fatal("plaintext escaped encrypted records")
		}
	}
	for _, create := range []bool{false, true} {
		f, err := os.OpenFile(path, os.O_RDWR, 0)
		if err != nil {
			t.Fatal(err)
		}
		if bad, err := NewStore(f, make([]byte, 32), create); err == nil {
			bad.Close()
			t.Fatal("wrong key or destructive reinitialization accepted")
		} else if openStatus(err) != 'V' {
			t.Fatal("unsafe volume was treated as retryable", err)
		}
	}
	s = testVolume(t, path, false)
	found, e := s.Lookup(1, secretName)
	expectOK(t, e)
	if found.Ino != id {
		t.Fatal("unstable inode")
	}
	testRead(t, s, id, 0, content)
	if got, e := s.Readlink(link.Ino); e != 0 || got != target {
		t.Fatal("lost symbolic link", e)
	}
	empty, err := os.Create(filepath.Join(dir, "empty"))
	if err != nil {
		t.Fatal(err)
	}
	if bad, err := NewStore(empty, make([]byte, 32), false); err == nil {
		bad.Close()
		t.Fatal("silently initialized a truncated Home")
	} else if openStatus(err) != 'V' {
		t.Fatal("truncated Home was treated as retryable", err)
	}
}

func TestHomeReopenWaitsForPreviousOwner(t *testing.T) {
	path := filepath.Join(t.TempDir(), "drive")
	s := testVolume(t, path, true)
	id := testCreate(t, s, 1, "profile", syscall.S_IFREG)
	file, err := os.OpenFile(path, os.O_RDWR, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	if err := lockHome(file, 30*time.Millisecond); err == nil || openStatus(err) != 'B' {
		t.Fatal("competing open did not report busy", err)
	}
	testWrite(t, s, id, 0, []byte("saved"))
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	reopened, err := NewStore(file, bytes.Repeat([]byte{42}, 32), false)
	if err != nil {
		t.Fatal(err)
	}
	testRead(t, reopened, id, 0, []byte("saved"))
	if err := reopened.Close(); err != nil {
		t.Fatal(err)
	}
}

func TestMigrationBatchesOnlyFreshDestination(t *testing.T) {
	path := filepath.Join(t.TempDir(), "document")
	stream := func(create, session bool) (*Store, error) {
		t.Helper()
		pair, err := unix.Socketpair(unix.AF_UNIX, unix.SOCK_STREAM, 0)
		if err != nil {
			t.Fatal(err)
		}
		defer unix.Close(pair[0])
		defer unix.Close(pair[1])
		fd, err := unix.Open(path, unix.O_RDWR|unix.O_CREAT, 0600)
		if err != nil {
			t.Fatal(err)
		}
		defer unix.Close(fd)
		request := append([]byte{0}, bytes.Repeat([]byte{42}, 32)...)
		if create {
			request[0] = 1
		}
		if err := unix.Sendmsg(pair[0], request, unix.UnixRights(fd), nil, 0); err != nil {
			t.Fatal(err)
		}
		return openVolume(pair[1], session)
	}
	if _, err := stream(true, true); err == nil || openStatus(err) != 'V' {
		t.Fatal("live guest could initialize a volume")
	}
	stage, err := stream(true, false)
	if err != nil {
		t.Fatal(err)
	}
	if !stage.db.NoSync {
		t.Fatal("stage retained per-transaction sync")
	}
	id := testCreate(t, stage, 1, "doc", syscall.S_IFREG)
	expectOK(t, stage.Sync())
	for i := 1; i <= stageSyncEvery+1; i++ {
		testWrite(t, stage, id, uint64(i-1), []byte{42})
		if stage.pending != i%stageSyncEvery {
			t.Fatal("unexpected checkpoint schedule", i, stage.pending)
		}
	}
	if err := stage.Close(); err != nil {
		t.Fatal(err)
	}
	for _, session := range []bool{false, true} {
		s, err := stream(false, session)
		if err != nil {
			t.Fatal(err)
		}
		if s.db.NoSync {
			t.Fatal("grouped sync escaped unpublished staging")
		}
		testRead(t, s, id, 0, bytes.Repeat([]byte{42}, stageSyncEvery+1))
		if err := s.Close(); err != nil {
			t.Fatal(err)
		}
	}
}

func TestHomeMediaFailureRequiresFreshOpen(t *testing.T) {
	for _, operation := range []string{"commit", "sync"} {
		t.Run(operation, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "drive")
			s := testVolume(t, path, true)
			id := testCreate(t, s, 1, "document", syscall.S_IFREG)
			testWrite(t, s, id, 0, []byte("original"))
			expectOK(t, s.Sync())
			// Simulate descriptor loss while bbolt still has a cached mapping.
			if err := s.file.Close(); err != nil {
				t.Fatal(err)
			}
			if operation == "commit" {
				if n, e := s.Write(id, 0, []byte("changed")); n != 0 || e == 0 {
					t.Fatal("acknowledged write after disconnect", n, e)
				}
			} else if s.Sync() == 0 {
				t.Fatal("acknowledged sync after disconnect")
			}
			if _, e := s.Lookup(1, "document"); e == 0 {
				t.Fatal("continued reading a stale mapping")
			}
			if s.Sync() == 0 || s.Close() == nil {
				t.Fatal("claimed a clean release after failed I/O")
			}
			reopened := testVolume(t, path, false)
			testRead(t, reopened, id, 0, []byte("original"))
			testWrite(t, reopened, id, 0, []byte("restored"))
		})
	}
}

func TestHomeRetryUsesOneFreshDescriptorAndSameIdentity(t *testing.T) {
	path := filepath.Join(t.TempDir(), "drive")
	s := testVolume(t, path, true)
	id := testCreate(t, s, 1, "file", syscall.S_IFREG)
	testWrite(t, s, id, 0, []byte("saved"))
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	for _, retry := range []string{"same", "wrong-key", "create", "stale-again"} {
		t.Run(retry, func(t *testing.T) {
			pair, err := unix.Socketpair(unix.AF_UNIX, unix.SOCK_STREAM, 0)
			if err != nil {
				t.Fatal(err)
			}
			defer unix.Close(pair[0])
			defer unix.Close(pair[1])
			send := func(flags int, create byte, key byte) {
				t.Helper()
				fd, err := unix.Open(path, flags, 0)
				if err != nil {
					t.Fatal(err)
				}
				defer unix.Close(fd)
				msg := append([]byte{create}, bytes.Repeat([]byte{key}, 32)...)
				if err := unix.Sendmsg(pair[0], msg, unix.UnixRights(fd), nil, 0); err != nil {
					t.Fatal(err)
				}
			}
			// O_PATH permits a stat but cannot be locked or used for I/O.
			send(unix.O_PATH, 0, 42)
			switch retry {
			case "same":
				send(unix.O_RDWR, 0, 42)
			case "wrong-key":
				send(unix.O_RDWR, 0, 43)
			case "create":
				send(unix.O_RDWR, 1, 42)
			case "stale-again":
				send(unix.O_PATH, 0, 42)
			}
			fresh, err := openVolume(pair[1], true)
			var status [2]byte
			if n, _, e := unix.Recvfrom(pair[0], status[:], unix.MSG_DONTWAIT); e != nil || n != 1 || status[0] != 'I' {
				t.Fatal("expected exactly one I/O retry", status, e)
			}
			if retry == "same" {
				if err != nil {
					t.Fatal(err)
				}
				testRead(t, fresh, id, 0, []byte("saved"))
				if err := fresh.Close(); err != nil {
					t.Fatal(err)
				}
			} else if err == nil || (retry != "stale-again" && openStatus(err) != 'V') {
				t.Fatal("invalid re-open accepted", err)
			}
		})
	}
}

func TestHomeVolumeSparseResizeAndRandomIO(t *testing.T) {
	path := filepath.Join(t.TempDir(), "card")
	s := testVolume(t, path, true)
	id := testCreate(t, s, 1, "database", syscall.S_IFREG)
	// Force multi-transaction writes, partial overwrite and >128-record
	// reclamation. Verify that truncated data never returns after growth.
	payload := bytes.Repeat([]byte("luminux!"), (130*chunkSize)/8)
	testWrite(t, s, id, 0, payload)
	patch := bytes.Repeat([]byte("patch"), 11)
	testWrite(t, s, id, chunkSize-7, patch)
	copy(payload[chunkSize-7:], patch)
	testRead(t, s, id, 0, payload)
	const large = uint64(32<<30 + 193)
	testWrite(t, s, id, large, []byte("tail"))
	testRead(t, s, id, large-10, append(make([]byte, 10), "tail"...))
	if st, e := os.Stat(path); e != nil || st.Size() >= 100<<20 {
		t.Fatal("sparse write allocated a full working image", e)
	}
	size := uint64(chunkSize + 3)
	_, e := s.Set(id, nil, &size, nil, nil)
	expectOK(t, e)
	clear(payload[size:])
	size = large + 4
	atime, mtime, mode := int64(1234), int64(4567), uint32(06754)
	_, e = s.Set(id, &mode, &size, &atime, &mtime)
	expectOK(t, e)
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	s = testVolume(t, path, false)
	after, e := s.Get(id)
	expectOK(t, e)
	if after.Atime != atime || after.Mtime != mtime || after.Size != size || after.Mode != syscall.S_IFREG|0754 {
		t.Fatalf("metadata changed %+v", after)
	}
	testRead(t, s, id, large, make([]byte, 4))
	testRead(t, s, id, 0, payload)
	size = 0
	_, e = s.Set(id, nil, &size, nil, nil)
	expectOK(t, e)
	testWrite(t, s, id, 16385, []byte("a"))
	testRead(t, s, id, 16380, []byte{0, 0, 0, 0, 0, 'a'})
	if _, e := s.Write(id, ^uint64(0), []byte{1}); e != syscall.EFBIG {
		t.Fatal(e)
	}
}

func TestHomeVolumeUnlinkedOpenAndInterruptedSession(t *testing.T) {
	path := filepath.Join(t.TempDir(), "sd")
	s := testVolume(t, path, true)
	for _, abandon := range []bool{false, true} {
		ino := testCreate(t, s, 1, "cache", syscall.S_IFREG)
		expectOK(t, s.Open(ino))
		expectOK(t, s.Open(ino))
		link, e := s.Link(1, "other", ino)
		expectOK(t, e)
		if link.Nlink != 2 {
			t.Fatal(link.Nlink)
		}
		expectOK(t, s.Remove(1, "cache", false))
		expectOK(t, s.Remove(1, "other", false))
		s.Release(ino)
		testWrite(t, s, ino, 3, []byte("open"))
		testRead(t, s, ino, 0, []byte("\x00\x00\x00open"))
		if abandon {
			if err := s.Close(); err != nil {
				t.Fatal(err)
			}
			s = testVolume(t, path, false)
		} else {
			s.Release(ino)
		}
		if _, e := s.Get(ino); e != syscall.ENOENT {
			t.Fatal("unlinked inode survived", e)
		}
	}
}

func TestHomeVolumeDirectoryOperations(t *testing.T) {
	s := testVolume(t, filepath.Join(t.TempDir(), "media"), true)
	left := testCreate(t, s, 1, "left", syscall.S_IFDIR)
	right := testCreate(t, s, 1, "right", syscall.S_IFDIR)
	sub := testCreate(t, s, left, "sub", syscall.S_IFDIR)
	id := testCreate(t, s, sub, "file", syscall.S_IFREG)
	other := testCreate(t, s, right, "other", syscall.S_IFREG)
	if e := s.Rename(1, "left", sub, "cycle", 0); e != syscall.EINVAL {
		t.Fatal(e)
	}
	if _, e := s.Link(1, "bad", sub); e != syscall.EPERM {
		t.Fatal(e)
	}
	if e := s.Remove(1, "left", true); e != syscall.ENOTEMPTY {
		t.Fatal(e)
	}
	if e := s.Rename(sub, "file", right, "other", 1); e != syscall.EEXIST {
		t.Fatal(e)
	}
	expectOK(t, s.Rename(left, "sub", right, "other", 2))
	leftInfo, e := s.Get(left)
	expectOK(t, e)
	rightInfo, e := s.Get(right)
	expectOK(t, e)
	if leftInfo.Nlink != 2 || rightInfo.Nlink != 3 {
		t.Fatal("lost directory link counts", leftInfo.Nlink, rightInfo.Nlink)
	}
	list, e := s.List(left)
	expectOK(t, e)
	if len(list) != 1 || list[0].Name != "sub" || list[0].Attr.Ino != other {
		t.Fatal(list)
	}
	expectOK(t, s.Rename(sub, "file", left, "sub", 0))
	a, e := s.Lookup(left, "sub")
	expectOK(t, e)
	if a.Ino != id {
		t.Fatal(a)
	}
	expectOK(t, s.Remove(right, "other", true))
	for _, bad := range []string{"", ".", "..", "/etc", "a/b", "\x00"} {
		if _, e := s.Create(left, bad, syscall.S_IFREG, ""); e == 0 {
			t.Fatal("invalid name accepted")
		}
	}
}

func TestHomeVolumeCorruptionDoesNotBecomeAHole(t *testing.T) {
	for _, damage := range []string{"bitflip", "remove", "swap", "map", "filename", "inode"} {
		t.Run(damage, func(t *testing.T) {
			s := testVolume(t, filepath.Join(t.TempDir(), "card"), true)
			id := testCreate(t, s, 1, "victim", syscall.S_IFREG)
			testWrite(t, s, id, 0, bytes.Repeat([]byte{7}, chunkSize+1))
			err := s.db.Update(func(tx *bolt.Tx) error {
				b := tx.Bucket(bucketName)
				k := slot('b', id, 0)
				switch damage {
				case "remove":
					return b.Delete(k)
				case "swap":
					return b.Put(k, bytes.Clone(b.Get(slot('b', id, 1))))
				case "map":
					return b.Delete(slot('g', id, 0))
				case "filename":
					k = (&operation{Store: s}).dirKey(1, "victim")
				case "inode":
					k = record('i', id)
				}
				v := bytes.Clone(b.Get(k))
				v[len(v)-1] ^= 1
				return b.Put(k, v)
			})
			if err != nil {
				t.Fatal(err)
			}
			if damage == "filename" {
				if _, e := s.Lookup(1, "victim"); e != syscall.EIO {
					t.Fatal(e)
				}
			} else if _, e := s.Read(id, 0, make([]byte, 1)); e != syscall.EIO {
				t.Fatal("corruption didn't fail closed", e)
			}
		})
	}
}

func TestHomeVolumeParallelDisjointWrites(t *testing.T) {
	s := testVolume(t, filepath.Join(t.TempDir(), "drive"), true)
	id := testCreate(t, s, 1, "parallel", syscall.S_IFREG)
	var wg sync.WaitGroup
	for i := 0; i < 16; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			if n, e := s.Write(id, uint64(i), []byte{byte(i)}); e != 0 || n != 1 {
				t.Error(i, n, e)
			}
		}(i)
	}
	wg.Wait()
	testRead(t, s, id, 0, []byte{0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15})
}
