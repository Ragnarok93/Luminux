// SPDX-License-Identifier: GPL-3.0-or-later
package main

import (
	"bytes"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"io"
	"os"
	"sort"
	"strings"
	"sync"
	"syscall"
	"time"

	bolt "go.etcd.io/bbolt"
	bolterr "go.etcd.io/bbolt/errors"
)

// The only data file is the seekable Android document. Each transaction
// commits both bytes and metadata. There is no path lookup or sidecar file.
// Keys reveal record kind, inode numbers, block offsets and equality of
// names within one directory. Names, link targets, contents and attributes
// are sealed independently. The record key is authenticated with its value.
// Like other file systems on removable media this does not prevent rollback
// of a drive to an earlier valid state. Always run in the unprivileged daemon.
type Store struct {
	mu       sync.Mutex
	db       *bolt.DB
	file     *os.File
	enc      cipher.AEAD
	index    []byte
	refs     map[uint64]uint64
	trimDue  bool
	failed   error // a failed commit or sync is sticky until a fresh open
	pending  int   // transactions since the last staging sync
}

type Attr struct {
	Ino, Size           uint64
	Mode, Nlink         uint32
	Atime, Mtime, Ctime int64
}

type Entry struct {
	Name string
	Attr Attr
}

type nodeHeader struct {
	Attr
	Parent   uint64 // authoritative for directories only
	Children uint64
}

type inode struct {
	nodeHeader
	aux []byte // encrypted symlink bytes, or presence bitmap of block groups
}

func (n inode) kind() uint32 { return n.Mode & syscall.S_IFMT }

const (
	chunkSize = 32 << 10
	groupSize = 2048 // one encrypted 256-byte bitmap per 64 MiB of data
	maxSize   = 4 << 40
	txnBytes  = 1 << 20
	// FUSE negotiates writes of up to 128 KiB. Bound writeback to at
	// most 16 MiB of payload or 128 metadata updates between checkpoints.
	stageSyncEvery = 128
)

var (
	bucketName = []byte("Luminux-Home-1")
	nextKey    = []byte("next")
	order      = binary.BigEndian
	errInvalidHome = errors.New("invalid Home volume")
)

// A prior detached session can still be draining its mount. Never break
// its lock. Check for a blank document *after* obtaining the lock. bbolt
// would otherwise initialize an existing volume truncated while waiting.
// On Linux, bbolt's flock on this same open file description keeps the
// lock held continuously, including across its second fstat.
func lockHome(file *os.File, timeout time.Duration) error {
	deadline := time.Now().Add(timeout)
	for {
		err := syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
		if err != syscall.EWOULDBLOCK && err != syscall.EINTR {
			return err
		}
		left := time.Until(deadline)
		if left <= 0 {
			return bolterr.ErrTimeout
		}
		time.Sleep(min(left, 50*time.Millisecond))
	}
}

// NewStore takes ownership of file on both success and failure. Refuse to
// initialize a populated volume or silently replace a truncated one.
func NewStore(file *os.File, key []byte, create bool) (*Store, error) {
	if file == nil {
		return nil, syscall.EBADF
	}
	if err := lockHome(file, 5*time.Second); err != nil {
		file.Close()
		return nil, err
	}
	info, err := file.Stat()
	if err == nil && (!info.Mode().IsRegular() || create != (info.Size() == 0) || len(key) != 32) {
		err = errInvalidHome
	}
	if err != nil {
		_ = syscall.Flock(int(file.Fd()), syscall.LOCK_UN)
		file.Close()
		return nil, err
	}
	derive := func(label string) []byte {
		h := hmac.New(sha256.New, key)
		h.Write([]byte("Luminux-Home-1/" + label))
		return h.Sum(nil)
	}
	block, err := aes.NewCipher(derive("records"))
	if err != nil {
		file.Close()
		return nil, err
	}
	enc, err := cipher.NewGCM(block)
	if err != nil {
		file.Close()
		return nil, err
	}
	db, err := bolt.Open("home", 0600, &bolt.Options{
		Timeout:  time.Second,
		PageSize: 4096,
		OpenFile: func(_ string, _ int, _ os.FileMode) (*os.File, error) {
			return file, nil
		},
	})
	if err != nil {
		file.Close()
		return nil, err
	}
	s := &Store{db: db, file: file, enc: enc, index: derive("names"), refs: make(map[uint64]uint64)}
	if create {
		err = db.Update(func(tx *bolt.Tx) error {
			b, e := tx.CreateBucket(bucketName)
			if e != nil {
				return e
			}
			op := operation{Store: s, b: b}
			if e := op.put(nextKey, order.AppendUint64(nil, 2)); e != nil {
				return e
			}
			now := time.Now().UnixNano()
			root := inode{nodeHeader: nodeHeader{
				Attr: Attr{1, 0, syscall.S_IFDIR | 0700, 2, now, now, now}, Parent: 1,
			}}
			return op.save(root)
		})
	}
	if err == nil {
		err = s.run(false, func(o *operation) error {
			n, e := o.node(1)
			if e != nil || n.kind() != syscall.S_IFDIR || n.Parent != 1 || n.Nlink < 2 {
				return syscall.EIO
			}
			_, e = o.next()
			return e
		})
		if err != nil {
			err = errors.Join(errInvalidHome, err)
		}
	}
	if err == nil {
		err = s.reap()
	}
	if err != nil {
		db.Close()
		return nil, err
	}
	return s, nil
}

func (s *Store) Close() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.db == nil {
		return nil
	}
	// fsync includes file size/metadata on removable filesystems. Always
	// release the lock, even when an earlier write could not be committed.
	err := errors.Join(s.failed, s.file.Sync(), s.db.Close())
	s.db = nil
	return err
}

func errnoOf(err error) syscall.Errno {
	if err == nil {
		return 0
	}
	var code syscall.Errno
	if errors.As(err, &code) && code != 0 {
		return code
	}
	return syscall.EIO
}

func (s *Store) Sync() syscall.Errno {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.db == nil {
		return syscall.EBADF
	}
	if s.failed == nil {
		s.failed = s.db.Sync()
		s.pending = 0
	}
	return errnoOf(s.failed)
}

func (s *Store) Space() (uint64, uint64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var st syscall.Statfs_t
	if s.db == nil || s.failed != nil || syscall.Fstatfs(int(s.file.Fd()), &st) != nil {
		return 0, 0
	}
	return uint64(st.Bavail) * uint64(st.Bsize), uint64(st.Blocks) * uint64(st.Bsize)
}

type operation struct {
	*Store
	b *bolt.Bucket
	trim bool
}

// Once a transaction fails outside its callback the old mapping can no
// longer be trusted, even when a later fdatasync would return success.
// Ordinary guest errors (ENOENT, EEXIST, etc.) only roll back that request.
func (s *Store) update(fn func(*bolt.Tx) error) error {
	var rejected bool
	err := s.db.Update(func(tx *bolt.Tx) error {
		err := fn(tx)
		rejected = err != nil
		return err
	})
	if err != nil && !rejected {
		s.failed = err
	}
	// bbolt normally flushes twice per mutation. For a new, unpublished
	// migration target group these flushes. Explicit fsync and final close
	// still force all writes, and a failed checkpoint poisons the move.
	if err == nil && s.db.NoSync {
		s.pending++
		if s.pending >= stageSyncEvery {
			err = s.db.Sync()
			s.failed = err
			s.pending = 0
		}
	}
	return err
}

// Called under mu or during initialization.
func (s *Store) run(write bool, fn func(*operation) error) error {
	if s.db == nil {
		return syscall.EBADF
	}
	if s.failed != nil {
		return s.failed
	}
	exec := s.db.View
	if write {
		// Never allow a later write to reuse offsets awaiting reclamation.
		if s.trimDue {
			if err := s.trim(); err != nil {
				return err
			}
			s.trimDue = false
		}
		exec = s.update
	}
	var trim bool
	err := exec(func(tx *bolt.Tx) error {
		b := tx.Bucket(bucketName)
		if b == nil {
			return syscall.EIO
		}
		o := &operation{Store: s, b: b}
		err := fn(o)
		trim = o.trim
		return err
	})
	if trim {
		s.trimDue = true
		if err == nil {
			err = s.trim()
			s.trimDue = err != nil
		}
	}
	return err
}

func (s *Store) access(write bool, fn func(*operation) error) syscall.Errno {
	s.mu.Lock()
	defer s.mu.Unlock()
	return errnoOf(s.run(write, fn))
}

func record(kind byte, ino uint64) []byte {
	return order.AppendUint64([]byte{kind}, ino)
}

func slot(kind byte, ino, i uint64) []byte {
	return order.AppendUint64(record(kind, ino), i)
}

func (o *operation) put(k, plain []byte) error {
	nonce := make([]byte, o.enc.NonceSize(), o.enc.NonceSize()+o.enc.Overhead()+len(plain))
	if _, err := io.ReadFull(rand.Reader, nonce); err != nil {
		return err
	}
	return o.b.Put(k, o.enc.Seal(nonce, nonce, plain, k))
}

func (o *operation) unseal(k, v []byte) ([]byte, error) {
	n := o.enc.NonceSize()
	if len(v) < n+o.enc.Overhead() || len(v) > n+o.enc.Overhead()+chunkSize {
		return nil, syscall.EIO
	}
	p, err := o.enc.Open(nil, v[:n], v[n:], k)
	if err != nil {
		return nil, syscall.EIO
	}
	return p, nil
}

func (o *operation) get(k []byte) ([]byte, error) {
	return o.unseal(k, o.b.Get(k))
}

func (o *operation) next() (uint64, error) {
	b, e := o.get(nextKey)
	if e != nil || len(b) != 8 || order.Uint64(b) < 2 || order.Uint64(b) == ^uint64(0) {
		return 0, syscall.EIO
	}
	return order.Uint64(b), nil
}

func (o *operation) node(ino uint64) (inode, error) {
	var n inode
	k := record('i', ino)
	v := o.b.Get(k)
	if v == nil {
		return n, syscall.ENOENT
	}
	p, err := o.unseal(k, v)
	if err != nil {
		return n, err
	}
	count, err := binary.Decode(p, order, &n.nodeHeader)
	if err != nil || n.Ino != ino || n.Size > maxSize {
		return n, syscall.EIO
	}
	n.aux = p[count:]
	return n, nil
}

func (o *operation) save(n inode) error {
	buf, e := binary.Append(nil, order, n.nodeHeader)
	if e != nil {
		return e
	}
	return o.put(record('i', n.Ino), append(buf, n.aux...))
}

func checkName(name string) error {
	if len(name) > 255 {
		return syscall.ENAMETOOLONG
	}
	if name == "" || name == "." || name == ".." || strings.ContainsAny(name, "/\x00") {
		return syscall.EINVAL
	}
	return nil
}

func (o *operation) dir(id uint64) (inode, error) {
	n, err := o.node(id)
	if err != nil {
		return n, err
	}
	if n.kind() != syscall.S_IFDIR {
		return n, syscall.ENOTDIR
	}
	if n.Nlink == 0 {
		return n, syscall.ENOENT
	}
	return n, nil
}

func (o *operation) dirKey(parent uint64, name string) []byte {
	h := hmac.New(sha256.New, o.index)
	prefix := record('d', parent)
	h.Write(prefix)
	h.Write([]byte(name))
	return h.Sum(prefix)
}

func (o *operation) entry(parent uint64, k, v []byte) (string, inode, error) {
	p, e := o.unseal(k, v)
	if e != nil || len(p) <= 8 {
		return "", inode{}, syscall.EIO
	}
	name := string(p[8:])
	if checkName(name) != nil || !hmac.Equal(k, o.dirKey(parent, name)) {
		return "", inode{}, syscall.EIO
	}
	n, err := o.node(order.Uint64(p))
	if err != nil || n.Nlink == 0 || (n.kind() == syscall.S_IFDIR && n.Parent != parent) {
		return "", inode{}, syscall.EIO
	}
	return name, n, nil
}

func (o *operation) find(parent uint64, name string) (inode, error) {
	if err := checkName(name); err != nil {
		return inode{}, err
	}
	k := o.dirKey(parent, name)
	v := o.b.Get(k)
	if v == nil {
		return inode{}, syscall.ENOENT
	}
	actual, n, e := o.entry(parent, k, v)
	if e != nil || actual != name {
		return n, syscall.EIO
	}
	return n, nil
}

func (s *Store) Get(ino uint64) (a Attr, err syscall.Errno) {
	err = s.access(false, func(o *operation) error {
		n, e := o.node(ino)
		a = n.Attr
		return e
	})
	return
}

func (s *Store) Lookup(parent uint64, name string) (a Attr, err syscall.Errno) {
	err = s.access(false, func(o *operation) error {
		if _, e := o.dir(parent); e != nil {
			return e
		}
		n, e := o.find(parent, name)
		a = n.Attr
		return e
	})
	return
}

func (s *Store) List(parent uint64) (entries []Entry, err syscall.Errno) {
	err = s.access(false, func(o *operation) error {
		d, e := o.dir(parent)
		if e != nil {
			return e
		}
		prefix := record('d', parent)
		c := o.b.Cursor()
		for k, v := c.Seek(prefix); bytes.HasPrefix(k, prefix); k, v = c.Next() {
			name, n, e := o.entry(parent, k, v)
			if e != nil {
				return e
			}
			entries = append(entries, Entry{name, n.Attr})
		}
		if uint64(len(entries)) != d.Children {
			return syscall.EIO
		}
		return nil
	})
	if err != 0 {
		return nil, err
	}
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name < entries[j].Name })
	return
}

func (s *Store) Readlink(ino uint64) (target string, err syscall.Errno) {
	err = s.access(false, func(o *operation) error {
		n, e := o.node(ino)
		if e != nil {
			return e
		}
		if n.kind() != syscall.S_IFLNK {
			return syscall.EINVAL
		}
		target = string(n.aux)
		return nil
	})
	return
}

func (o *operation) attach(d *inode, name string, n inode) error {
	if n.kind() == syscall.S_IFDIR {
		if d.Nlink == ^uint32(0) {
			return syscall.EMLINK
		}
		d.Nlink++
	}
	d.Children++
	d.Mtime = time.Now().UnixNano()
	d.Ctime = d.Mtime
	if e := o.put(o.dirKey(d.Ino, name), append(order.AppendUint64(nil, n.Ino), name...)); e != nil {
		return e
	}
	return o.save(*d)
}

func (o *operation) detach(d *inode, name string, n inode) error {
	if d.Children == 0 {
		return syscall.EIO
	}
	if n.kind() == syscall.S_IFDIR {
		if d.Nlink <= 2 {
			return syscall.EIO
		}
		d.Nlink--
	}
	d.Children--
	d.Mtime = time.Now().UnixNano()
	d.Ctime = d.Mtime
	if e := o.b.Delete(o.dirKey(d.Ino, name)); e != nil {
		return e
	}
	return o.save(*d)
}

func (o *operation) vacant(parent uint64, name string) (inode, error) {
	d, err := o.dir(parent)
	if err != nil {
		return d, err
	}
	_, err = o.find(parent, name)
	if err == nil {
		return d, syscall.EEXIST
	}
	if err != syscall.ENOENT {
		return d, err
	}
	return d, nil
}

func (s *Store) Create(parent uint64, name string, mode uint32, target string) (a Attr, err syscall.Errno) {
	err = s.access(true, func(o *operation) error {
		d, e := o.vacant(parent, name)
		if e != nil {
			return e
		}
		id, e := o.next()
		if e != nil || o.b.Get(record('i', id)) != nil {
			return syscall.EIO
		}
		now := time.Now().UnixNano()
		n := inode{nodeHeader: nodeHeader{
			Attr: Attr{id, 0, mode & (syscall.S_IFMT | 01777), 1, now, now, now},
		}}
		switch n.kind() {
		case syscall.S_IFDIR:
			n.Parent, n.Nlink = parent, 2
		case syscall.S_IFLNK:
			if len(target) > 4095 {
				return syscall.ENAMETOOLONG
			}
			if target == "" || strings.IndexByte(target, 0) >= 0 {
				return syscall.EINVAL
			}
			n.Size, n.aux = uint64(len(target)), []byte(target)
		case syscall.S_IFREG, syscall.S_IFSOCK, syscall.S_IFIFO:
		default:
			return syscall.EPERM
		}
		if e := o.put(nextKey, order.AppendUint64(nil, id+1)); e != nil {
			return e
		}
		if e := o.save(n); e != nil {
			return e
		}
		a = n.Attr
		return o.attach(&d, name, n)
	})
	return
}

func (s *Store) Link(parent uint64, name string, ino uint64) (a Attr, err syscall.Errno) {
	err = s.access(true, func(o *operation) error {
		d, e := o.vacant(parent, name)
		if e != nil {
			return e
		}
		n, e := o.node(ino)
		if e != nil {
			return e
		}
		if n.kind() == syscall.S_IFDIR {
			return syscall.EPERM
		}
		if n.Nlink == 0 {
			return syscall.ENOENT
		}
		if n.Nlink == ^uint32(0) {
			return syscall.EMLINK
		}
		n.Nlink++
		n.Ctime = time.Now().UnixNano()
		if e := o.save(n); e != nil {
			return e
		}
		a = n.Attr
		return o.attach(&d, name, n)
	})
	return
}

func (o *operation) retire(n inode) error {
	if e := o.b.Delete(record('i', n.Ino)); e != nil {
		return e
	}
	if e := o.b.Delete(record('u', n.Ino)); e != nil {
		return e
	}
	if n.kind() == syscall.S_IFREG && n.Size > 0 {
		return o.queue(n.Ino, 0)
	}
	return nil
}

func (o *operation) unlink(parent *inode, name string, n inode, dir bool) error {
	if n.kind() == syscall.S_IFDIR {
		if !dir {
			return syscall.EISDIR
		}
		prefix := record('d', n.Ino)
		if k, _ := o.b.Cursor().Seek(prefix); n.Children != 0 || bytes.HasPrefix(k, prefix) {
			return syscall.ENOTEMPTY
		}
		n.Nlink = 0
	} else {
		if dir {
			return syscall.ENOTDIR
		}
		n.Nlink--
	}
	if e := o.detach(parent, name, n); e != nil {
		return e
	}
	n.Ctime = time.Now().UnixNano()
	if n.Nlink == 0 {
		if o.refs[n.Ino] == 0 {
			return o.retire(n)
		}
		// Keep unlinked open inodes until final close. On daemon death
		// all handles disappear, so the next mount also reaps this list.
		if e := o.put(record('u', n.Ino), []byte{1}); e != nil {
			return e
		}
	}
	return o.save(n)
}

func (s *Store) Remove(parent uint64, name string, dir bool) syscall.Errno {
	return s.access(true, func(o *operation) error {
		d, e := o.dir(parent)
		if e != nil {
			return e
		}
		n, e := o.find(parent, name)
		if e != nil {
			return e
		}
		return o.unlink(&d, name, n, dir)
	})
}

func (o *operation) checkMove(n inode, dest inode) error {
	if n.kind() != syscall.S_IFDIR {
		return nil
	}
	for depth := 0; depth < 4096; depth++ {
		if dest.Ino == n.Ino {
			return syscall.EINVAL
		}
		if dest.Ino == 1 {
			return nil
		}
		var err error
		dest, err = o.dir(dest.Parent)
		if err != nil {
			return syscall.EIO
		}
	}
	return syscall.ELOOP
}

func (o *operation) move(n inode, d *inode, name string) error {
	if n.kind() == syscall.S_IFDIR {
		n.Parent = d.Ino
	}
	n.Ctime = time.Now().UnixNano()
	if e := o.save(n); e != nil {
		return e
	}
	return o.attach(d, name, n)
}

func (s *Store) Rename(parent uint64, name string, newParent uint64, newName string, flags uint32) syscall.Errno {
	const noReplace, exchange = 1, 2
	if flags != 0 && flags != noReplace && flags != exchange {
		return syscall.EINVAL
	}
	return s.access(true, func(o *operation) error {
		from, e := o.dir(parent)
		if e != nil {
			return e
		}
		to, e := o.dir(newParent)
		if e != nil {
			return e
		}
		dest := &to
		if parent == newParent {
			dest = &from
		}
		n, e := o.find(parent, name)
		if e != nil {
			return e
		}
		old, e := o.find(newParent, newName)
		exists := e == nil
		if e != nil && (e != syscall.ENOENT || flags == exchange) {
			return e
		}
		if exists && flags == noReplace {
			return syscall.EEXIST
		}
		if exists && old.Ino == n.Ino {
			return nil
		}
		if e := o.checkMove(n, to); e != nil {
			return e
		}
		if flags == exchange {
			if e := o.checkMove(old, from); e != nil {
				return e
			}
			if e := o.detach(dest, newName, old); e != nil {
				return e
			}
		} else if exists {
			if e := o.unlink(dest, newName, old, n.kind() == syscall.S_IFDIR); e != nil {
				return e
			}
		}
		if e := o.detach(&from, name, n); e != nil {
			return e
		}
		if flags == exchange {
			if e := o.move(old, &from, name); e != nil {
				return e
			}
		}
		return o.move(n, dest, newName)
	})
}

func (s *Store) Open(ino uint64) syscall.Errno {
	return s.access(false, func(o *operation) error {
		if _, e := o.node(ino); e != nil {
			return e
		}
		s.refs[ino]++
		return nil
	})
}

func (s *Store) Release(ino uint64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.refs[ino] == 0 {
		return
	}
	s.refs[ino]--
	if s.refs[ino] != 0 {
		return
	}
	delete(s.refs, ino)
	var reap bool
	if s.run(false, func(o *operation) error {
		reap = o.b.Get(record('u', ino)) != nil
		return nil
	}) == nil && reap {
		// On failure the persisted orphan record stays for next mount.
		_ = s.run(true, func(o *operation) error { return o.orphan(ino) })
	}
}

func (o *operation) orphan(ino uint64) error {
	v, err := o.get(record('u', ino))
	if err != nil || !bytes.Equal(v, []byte{1}) {
		return syscall.EIO
	}
	n, err := o.node(ino)
	if err != nil || n.Nlink != 0 || ino == 1 {
		return syscall.EIO
	}
	return o.retire(n)
}

func (s *Store) reap() error {
	if err := s.trim(); err != nil {
		return err
	}
	for {
		var id uint64
		err := s.run(false, func(o *operation) error {
			k, _ := o.b.Cursor().Seek([]byte{'u'})
			if len(k) != 0 && k[0] == 'u' {
				if len(k) != 9 || order.Uint64(k[1:]) < 2 {
					return syscall.EIO
				}
				id = order.Uint64(k[1:])
			}
			return nil
		})
		if err != nil || id == 0 {
			return err
		}
		if err := s.run(true, func(o *operation) error { return o.orphan(id) }); err != nil {
			return err
		}
	}
}

// Two levels of authenticated presence bits distinguish an intentional
// sparse hole from a missing data record. Even the last byte of a 4 TiB
// sparse file only needs an 8 KiB root map and a single group bitmap.
func bitSet(b []byte, i uint64) bool {
	return i/8 < uint64(len(b)) && b[i/8]&(1<<(i%8)) != 0
}

func setBit(b []byte, i uint64) []byte {
	if size := int(i/8) + 1; len(b) < size {
		b = append(b, make([]byte, size-len(b))...)
	}
	b[i/8] |= 1 << (i%8)
	return b
}

func trimBits(b []byte, count uint64) []byte {
	if count >= uint64(len(b))*8 {
		return b
	}
	if count%8 != 0 {
		b[count/8] &= (1 << (count % 8)) - 1
	}
	return bytes.TrimRight(b[:(count+7)/8], "\x00")
}

func (o *operation) group(n inode, g uint64) ([]byte, error) {
	if !bitSet(n.aux, g) {
		return nil, nil
	}
	b, err := o.get(slot('g', n.Ino, g))
	if err != nil || len(b) == 0 || len(b) > groupSize/8 {
		return nil, syscall.EIO
	}
	return b, nil
}

func (o *operation) block(n inode, i uint64) ([]byte, []byte, error) {
	mask, err := o.group(n, i/groupSize)
	if err != nil || !bitSet(mask, i%groupSize) {
		return nil, mask, err
	}
	b, err := o.get(slot('b', n.Ino, i))
	if err != nil || len(b) == 0 || i*chunkSize+uint64(len(b)) > n.Size {
		return nil, nil, syscall.EIO
	}
	return b, mask, nil
}

func (o *operation) write(n *inode, off uint64, data []byte) error {
	for len(data) != 0 {
		i, at := off/chunkSize, int(off%chunkSize)
		b, mask, e := o.block(*n, i)
		if e != nil {
			return e
		}
		take := min(len(data), chunkSize-at)
		if !bitSet(mask, i%groupSize) {
			n.aux = setBit(n.aux, i/groupSize)
			if e := o.put(slot('g', n.Ino, i/groupSize), setBit(mask, i%groupSize)); e != nil {
				return e
			}
		}
		if len(b) < at+take {
			b = append(b, make([]byte, at+take-len(b))...)
		}
		copy(b[at:], data[:take])
		if e := o.put(slot('b', n.Ino, i), b); e != nil {
			return e
		}
		off += uint64(take)
		data = data[take:]
	}
	n.Size = max(n.Size, off)
	n.Mtime = time.Now().UnixNano()
	n.Ctime = n.Mtime
	return o.save(*n)
}

func regularFile(n inode) error {
	switch n.kind() {
	case syscall.S_IFREG:
		return nil
	case syscall.S_IFDIR:
		return syscall.EISDIR
	default:
		return syscall.EINVAL
	}
}

func (s *Store) Write(ino, offset uint64, src []byte) (int, syscall.Errno) {
	if offset > maxSize || uint64(len(src)) > maxSize-offset {
		return 0, syscall.EFBIG
	}
	used := 0
	for len(src) > 0 {
		take := min(len(src), txnBytes)
		err := s.access(true, func(o *operation) error {
			n, e := o.node(ino)
			if e != nil {
				return e
			}
			if e := regularFile(n); e != nil {
				return e
			}
			return o.write(&n, offset+uint64(used), src[:take])
		})
		if err != 0 {
			return used, err
		}
		used += take
		src = src[take:]
	}
	return used, 0
}

func (s *Store) Read(ino, offset uint64, dst []byte) (int, syscall.Errno) {
	count := 0
	err := s.access(false, func(o *operation) error {
		n, e := o.node(ino)
		if e != nil {
			return e
		}
		if e := regularFile(n); e != nil {
			return e
		}
		for len(dst) > 0 && offset < n.Size {
			b, _, e := o.block(n, offset/chunkSize)
			if e != nil {
				return e
			}
			at := int(offset % chunkSize)
			take := min(len(dst), chunkSize-at, int(n.Size-offset))
			clear(dst[:take])
			if at < len(b) {
				copy(dst[:take], b[at:])
			}
			count += take
			offset += uint64(take)
			dst = dst[take:]
		}
		return nil
	})
	if err != 0 {
		return 0, err
	}
	return count, 0
}

// Shrink visible size and mask the old tail in one durable transaction.
// Purge unreachable block records afterwards in bounded transactions.
func (o *operation) shrink(n *inode, size uint64) error {
	if rem := size % chunkSize; rem != 0 {
		i := size/chunkSize
		b, _, e := o.block(*n, i)
		if e != nil {
			return e
		}
		if uint64(len(b)) > rem {
			if e := o.put(slot('b', n.Ino, i), b[:rem]); e != nil {
				return e
			}
		}
	}
	first := (size + chunkSize - 1) / chunkSize
	group := first/groupSize
	if rem := first%groupSize; rem != 0 && bitSet(n.aux, group) {
		b, e := o.group(*n, group)
		if e != nil {
			return e
		}
		b = trimBits(b, rem)
		if len(b) > 0 {
			if e := o.put(slot('g', n.Ino, group), b); e != nil {
				return e
			}
			group++
		}
	}
	n.aux = trimBits(n.aux, group)
	return o.queue(n.Ino, first)
}

func (s *Store) Set(ino uint64, mode *uint32, size *uint64, atime, mtime *int64) (a Attr, err syscall.Errno) {
	err = s.access(true, func(o *operation) error {
		n, e := o.node(ino)
		if e != nil {
			return e
		}
		n.Ctime = time.Now().UnixNano()
		if mode != nil {
			n.Mode = n.kind() | (*mode & 01777)
		}
		if size != nil {
			if e := regularFile(n); e != nil {
				return e
			}
			if *size > maxSize {
				return syscall.EFBIG
			}
			if *size < n.Size {
				if e := o.shrink(&n, *size); e != nil {
					return e
				}
			}
			n.Size = *size
			n.Mtime = n.Ctime
		}
		if atime != nil {
			n.Atime = *atime
		}
		if mtime != nil {
			n.Mtime = *mtime
		}
		a = n.Attr
		return o.save(n)
	})
	return
}

func (o *operation) queue(ino, first uint64) error {
	o.trim = true
	return o.put(record('t', ino), order.AppendUint64(nil, first))
}

// Iterate by key rather than by file length, including sparse files.
// Cursor keys are invalidated by Delete, so re-seek after each removal.
func (o *operation) purge(kind byte, ino, first uint64, left *int) error {
	prefix, start := record(kind, ino), slot(kind, ino, first)
	for *left > 0 {
		k, _ := o.b.Cursor().Seek(start)
		if !bytes.HasPrefix(k, prefix) {
			break
		}
		if len(k) != len(start) {
			return syscall.EIO
		}
		if e := o.b.Delete(k); e != nil {
			return e
		}
		(*left)--
	}
	return nil
}

func (s *Store) trim() error {
	for {
		var ino uint64
		err := s.db.View(func(tx *bolt.Tx) error {
			k, _ := tx.Bucket(bucketName).Cursor().Seek([]byte{'t'})
			if len(k) != 0 && k[0] == 't' {
				if len(k) != 9 || order.Uint64(k[1:]) < 2 {
					return syscall.EIO
				}
				ino = order.Uint64(k[1:])
			}
			return nil
		})
		if err != nil || ino == 0 {
			return err
		}
		err = s.update(func(tx *bolt.Tx) error {
			o := operation{Store: s, b: tx.Bucket(bucketName)}
			k := record('t', ino)
			v, e := o.get(k)
			if e != nil || len(v) != 8 {
				return syscall.EIO
			}
			first := order.Uint64(v)
			n, e := o.node(ino)
			if e == syscall.ENOENT {
				if first != 0 {
					return syscall.EIO
				}
			} else if e != nil || n.kind() != syscall.S_IFREG || first != (n.Size+chunkSize-1)/chunkSize {
				return syscall.EIO
			}
			group := first / groupSize
			if bitSet(n.aux, group) {
				group++
			}
			left := 128
			if e := o.purge('b', ino, first, &left); e != nil {
				return e
			}
			if e := o.purge('g', ino, group, &left); e != nil {
				return e
			}
			if left == 0 {
				return nil
			}
			return o.b.Delete(k)
		})
		if err != nil {
			return err
		}
	}
}
