# SPDX-License-Identifier: GPL-3.0-or-later
"""Read Mac bundle metadata without loading the executable or its libraries."""
from contextlib import contextmanager
from collections import deque
import os
import plistlib
import re
import struct
from xml.parsers.expat import ExpatError


class BundleError(Exception):
    pass


def restore_links(app, pending):
    # Frameworks commonly link from MacOS to ../Resources or ../Frameworks.
    # Check the entire graph before creating *any* links. Resolve each linked
    # component before a later '..' so a chain cannot escape the bundle.
    links = {target.relative_to(app).parts: link for target, link in pending}
    for origin in links:
        stack = list(origin[:-1])
        todo = deque([origin[-1]])
        hops = 0
        while todo:
            part = todo.popleft()
            if part in ("", "."):
                continue
            if part == "..":
                if not stack:
                    raise BundleError("A link points outside the Mac app.")
                stack.pop()
                continue
            stack.append(part)
            target = links.get(tuple(stack))
            if target is not None:
                hops += 1
                if hops > 40 or target.startswith("/") or not target or "\0" in target:
                    raise BundleError("Unsafe or circular framework link.")
                stack.pop()
                todo.extendleft(reversed(target.split("/")))
    # Parents were created while extracting regular files. An archive
    # cannot replace an existing directory with one of these links.
    for target, link in pending:
        target.symlink_to(link)


def _arm64_slice(file):
    # The Reef importer accepts both 32-bit and 64-bit Universal tables.
    # Retain the slice boundaries so inspection cannot read the next image.
    arm64 = 0x0100000C

    def thin(offset):
        file.seek(offset)
        data = file.read(32)
        return len(data) == 32 and struct.unpack_from("<II4xI", data) == (0xFEEDFACF, arm64, 2)

    size = file.seek(0, os.SEEK_END)
    if thin(0):
        return 0, size
    file.seek(0)
    header = file.read(8)
    if len(header) != 8:
        return None
    magic, count = struct.unpack(">II", header)
    if magic not in (0xCAFEBABE, 0xCAFEBABF) or count > 64:
        return None
    entry = struct.Struct(">IIIII" if magic == 0xCAFEBABE else ">IIQQII")
    table = file.read(count * entry.size)
    if len(table) != count * entry.size:
        return None
    for cpu, _, offset, length, *_ in entry.iter_unpack(table):
        if (cpu == arm64 and offset >= 8 + len(table) and length >= 32 and
                offset + length <= size and thin(offset)):
            return offset, length
    return None


def mac_arm64(file):
    return _arm64_slice(file) is not None


@contextmanager
def _executable(path):
    try:
        if path.suffix != ".app" or not path.is_dir():
            raise BundleError("Choose an application folder ending in .app.")
        contents = path.resolve() / "Contents"
        info = contents / "Info.plist"
        if not info.is_file() or not info.resolve().is_relative_to(contents):
            raise BundleError("Missing or invalid Info.plist.")
        with info.open("rb") as stream:
            data = stream.read(2**20 + 1)
        if len(data) > 2**20:
            raise BundleError("Missing or invalid Info.plist.")
        metadata = plistlib.loads(data)
        name = metadata["CFBundleExecutable"]
        if not isinstance(name, str) or not name or "/" in name or name in (".", ".."):
            raise BundleError("Invalid Mac executable name.")
        binary = contents / "MacOS" / name
        if not binary.is_file() or not binary.resolve().is_relative_to(contents):
            raise BundleError("This bundle is missing its executable.")
        with binary.open("rb") as file:
            image = _arm64_slice(file)
            if image is None:
                raise BundleError("Choose an Apple silicon or Universal Mac application. Intel-only apps cannot run here.")
            yield name, metadata.get("CFBundleIdentifier"), file, image
    except (plistlib.InvalidFileException, ExpatError, KeyError, TypeError, ValueError,
            OSError, RuntimeError, OverflowError, struct.error) as exc:
        raise BundleError("Could not read the Mac app. Check its files and try again.") from exc


def identify(path):
    with _executable(path) as (name, identifier, _, _):
        return name, identifier


def validate(path):
    return identify(path)[0]


# mach-o/loader.h: load, weak load, re-export, lazy load and upward load.
_WEAK = 0x80000018
_DYLIB_COMMANDS = (0x0C, _WEAK, 0x8000001F, 0x20, 0x80000023)
_FRAMEWORK = re.compile(rb"[A-Za-z0-9_+.-]{1,72}\.framework")


def inspect_bundle(path):
    """Return direct (required, weak) framework names, not a compatibility verdict."""
    invalid = "Could not read the ARM64 executable’s library list."
    with _executable(path) as (_, _, file, (offset, length)):
        file.seek(offset + 16)
        count, size = struct.unpack("<II", file.read(8))
        if count > 8192 or size > min(length - 32, 8 * 1024**2) or count * 8 > size:
            raise BundleError(invalid)
        file.seek(offset + 32)
        commands = file.read(size)
        if len(commands) != size:
            raise BundleError(invalid)

    required, weak = set(), set()
    pos = 0
    for _ in range(count):
        if pos + 8 > size:
            raise BundleError(invalid)
        kind, width = struct.unpack_from("<II", commands, pos)
        end = pos + width
        if width < 8 or width % 8 or end > size:
            raise BundleError(invalid)
        if kind in _DYLIB_COMMANDS:
            if width < 24:
                raise BundleError(invalid)
            start, marker = struct.unpack_from("<II", commands, pos + 8)
            if not 24 <= start < width:
                raise BundleError(invalid)
            stop = commands.find(b"\0", pos + start, end)
            if stop <= pos + start or stop - pos - start > 4096:
                raise BundleError(invalid)
            optional = kind == _WEAK
            # Newer dylib_use_command encodes a weak import in its flags.
            if marker == 0x1A741800 and start == 28:
                optional |= bool(commands[pos + 24] & 1)
            # A nested framework belongs to its innermost .framework directory.
            for part in reversed(commands[pos + start:stop].split(b"/")[:-1]):
                if _FRAMEWORK.fullmatch(part):
                    (weak if optional else required).add(part.decode("ascii"))
                    break
        pos = end
    if pos != size:
        raise BundleError(invalid)
    return tuple(sorted(required)), tuple(sorted(weak - required))
