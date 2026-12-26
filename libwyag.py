import argparse
import configparser
import os
import sys
import hashlib
import re
import zlib

from datetime import datetime
from fnmatch import fnmatch
from math import ceil

try:
    import grp, pwd
except ModuleNotFoundError:
    pass #These modules are not available on the Windows.

argparser = argparse.ArgumentParser(
    description="The Stupidiest Content tracker in the world."
)

argsubparsers = argparser.add_subparsers(
    title="Commands",
    dest="command",
)
argsubparsers.required = True

argsp = argsubparsers.add_parser(
    "init",
    help="Initialize a new, empty repository.",
)
argsp.add_argument(
    "path",
    nargs="?",
    default=".",
    help="Where to create the repository.",
)

argsp = argsubparsers.add_parser(
    "cat_file",
    help="Provide content of repository objects"
)
argsp.add_argument(
    "-t",
    metavar="type",
    dest="type",
    choices=["blob", "commit", "tag", "tree"],
    default="blob",
    help="Specify the type.",
)
argsp.add_argument(
    "object",
    metavar="object",
    help="The object to display.",
)

argsp = argsubparsers.add_parser(
    "hash-object",
    help="Compute object ID and optionally creates a blob from a file"
)
argsp.add_argument("-t",
    metavar="type",
    dest="type",
    choices=["blob", "commit", "tag", "tree"],
    default="blob",
    help="Specify the type",
)

argsp.add_argument("-w",
    dest="write",
    action="store_true",
    help="Actually write the object into the database",
)

argsp.add_argument("path",
    help="Read object from <files>"
)


def cmd_init(args):
    repo_create(args.path)


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    args = argparser.parse_args(argv)

    if args.command == "init":
        cmd_init(args)
    elif args.command == "cat_file":
        GitBlob.cmd_cat_file(args)
    elif args.command == "hash-object":
        GitBlob.cmd_hash_object(args)
    else:
        print("Bad Command.")

# def main(argv=sys.argv[1:]):
#     args = argparser.parse_args(argv)
#     match args.command:
#         case "add" : cmd_add(args)
#         case "case-file" : cmd_cat_file(args)
#         case "check-ignore" : cmd_check_ignore(args)
#         case "checkout" : cmd_commit(args)
#         case "commit" : cmd_commit(args)
#         case "hash-object" : cmd_hash_object(args)
#         case "init" : cmd_init(args)
#         case "cat-file" : GitBlob.cmd_cat_file(args)
#         case "log" : cmd_log(args)
#         case "ls-files" : cmd_ls_files(args)
#         case "ls-tree" : cmd_ls_tree(args)
#         case "rev-parse" : cmd_rev_parse(args)
#         case "rm" : cmd_rm(args)
#         case "show-ref" : cmd_show_ref(args)
#         case "status" : cmd_status(args)
#         case "tag" : cmd_tag(args)
#         case _ : print("Bad command.")

class GitRepository(object):
    """A Git repository."""

    worktree = None
    gitdir = None
    conf = None

    def __init__(self, path, force=False):
        self.worktree = path
        self.gitdir = os.path.join(path, ".git")

        if not (force or os.path.isdir(self.gitdir)):
            raise Exception(f"Not a Git repository {path}")

        self.conf = configparser.ConfigParser()
        cf = repo_file(self, "config")

        if cf and os.path.exists(cf):
            self.conf.read([cf])
        elif not force:
            raise Exception("Configuration file missing")

        if not force:
            vers = int(self.conf.get("core", "repositoryformatversion"))
            if vers != 0:
                raise Exception(
                    f"Unsupported repositoryformatversion: {vers}"
                )


def repo_path(repo, *path):
    """Compute a path under the repository's git directory."""
    return os.path.join(repo.gitdir, *path)


def repo_file(repo, *path, mkdir=False):
    """Compute and optionally create a repository file path."""
    if repo_dir(repo, *path[:-1], mkdir=mkdir):
        return repo_path(repo, *path)
    return None


def repo_dir(repo, *path, mkdir=False):
    """Compute a repository directory path, optionally creating it."""
    path = repo_path(repo, *path)

    if os.path.exists(path):
        if os.path.isdir(path):
            return path
        raise Exception(f"Not a directory {path}")

    if mkdir:
        os.makedirs(path)
        return path
    return None


def repo_create(path):
    """Create a new repository at path."""
    repo = GitRepository(path, True)

    if os.path.exists(repo.worktree):
        if not os.path.isdir(repo.worktree):
            raise Exception(f"{path} is not a directory!")
        if os.path.exists(repo.gitdir) and os.listdir(repo.gitdir):
            raise Exception(f"{path} is not empty")
    else:
        os.makedirs(repo.worktree)

    assert repo_dir(repo, "branches", mkdir=True)
    assert repo_dir(repo, "objects", mkdir=True)
    assert repo_dir(repo, "refs", "tags", mkdir=True)
    assert repo_dir(repo, "refs", "heads", mkdir=True)

    description_path = repo_file(repo, "description")
    with open(description_path, "w") as f:
        f.write(
            "Unnamed repository; edit this file 'description' "
            "to name the repository.\n"
        )

    head_path = repo_file(repo, "HEAD")
    with open(head_path, "w") as f:
        f.write("ref: refs/heads/master\n")

    config_path = repo_file(repo, "config")
    with open(config_path, "w") as f:
        config = repo_default_config()
        config.write(f)

    return repo


def repo_default_config():
    ret = configparser.ConfigParser()

    ret.add_section("core")
    ret.set("core", "repositoryformatversion", "0")
    ret.set("core", "filemode", "false")
    ret.set("core", "bare", "false")

    return ret


def repo_find(path=".", required=True):
    path = os.path.realpath(path)

    if os.path.isdir(os.path.join(path, ".git")):
        return GitRepository(path)

    # If we haven't returned, recurse in parent, if w
    parent = os.path.realpath(os.path.join(path, ".."))

    if parent == path:
        # Bottom case
        # os.path.join("/", "..") == "/":
        # If parent==path, then path is root.
        if required:
            raise Exception("No git directory.")
        else:
            return None

    #Recursive case
    return repo_find(parent, required)

class GitObject (object):
    def __init__(self, data=None):
        if data is not None:
            self.deserialize(data)
        else:
            self.init()

    def serialize(self, repo=None):
        """
        This function Must be implementes by subclasses.

        It must read the object's contents from self. data, a byte string, and do whatever it takes 
        to convert it into a meaningful representation. what exactly that means depend on each subclass.
        """

        raise Exception("Unimplemented!")

    def deserialize(self, data):
        raise Exception("Unimplemented!")
 
    def init(self):
        pass

    @staticmethod
    def object_read(repo, sha):
        """
        Read object sha from Git repository repo. Return a 
        GitObject whose exact type depends on the object.
        """

        path = repo_file(repo, "objects", sha[0:2], sha[2:])

        if not os.path.isfile(path):
            return None

        with open (path, "rb") as f:
            raw = zlib.decompress(f.read())

            #Read object type
            x = raw.find(b' ')
            if x < 0:
                raise Exception(f"Malformed object {sha}: missing object type")
            fmt = raw[0:x]

            #Read and validate object size
            y = raw.find(b'\x00', x)
            if y < 0:
                raise Exception(f"Malformed object {sha}: missing object size")
            size = int(raw[x:y].decode("ascii"))
            if size != len(raw)-y-1:
                raise Exception(f"Malformed object {sha}: bad length")

            # #Pick constructor
            match fmt:
                case b'commit' : c=GitCommit
                case b'tree' : c=GitTree
                case b'tag' : c=GitTag
                case b'blob' : c=GitBlob
                case _:
                    raise Exception(f"Unknown type {fmt.decode('ascii')} for object {sha}")

            # Call constructor and return object
            return c(raw[y+1:])

    @staticmethod
    def object_write(obj, repo=None):
        # Serialize object data
        data = obj.serialize(repo)
        # Add header
        result = obj.fmt + b' ' + str(len(data)).encode() + b'\x00' + data
        # Compute hash
        sha = hashlib.sha1(result).hexdigest()

        if repo:
            # Compute path
            path = repo_file(repo, "objects", sha[0:2], sha[2:], mkdir=True)

            if not os.path.exists(path):
                with open(path, 'wb') as f:
                    # Compress and write
                    f.write(zlib.compress(result))
        return sha


class GitBlob(GitObject):
    fmt=b'blob'

    @staticmethod
    def object_find(repo, name, fmt=None, follow=True):
            return name

    def serialize(self, repo=None):
        return self.blobdata

    def deserialize(self, data):
        self.blobdata = data

    @staticmethod
    def cmd_cat_file(args):
        repo = repo_find()
        GitBlob.cat_file(repo, args.object, fmt=args.type.encode())

    @staticmethod
    def cat_file(repo, obj, fmt=None):
        sha = GitBlob.object_find(repo, obj, fmt=fmt)
        parsed_object = GitObject.object_read(repo, sha)
        if parsed_object is None:
            raise Exception(f"Object {sha} not found")
        sys.stdout.buffer.write(parsed_object.serialize())

    @staticmethod
    def cmd_hash_object(args):
        if args.write:
            repo = repo_find()
        else:
            repo = None

        with open(args.path, "rb") as fd:
            sha = GitBlob.object_hash(fd, args.type.encode(), repo)
            print(sha)

    @staticmethod
    def cmd_hash_objects(args):
        GitBlob.cmd_hash_object(args)

    @staticmethod
    def object_hash(fd, fmt, repo=None):
        """ Hash object, writing it to repo if provided."""
        data = fd.read()

        # Choose constructor according to fmt argument
        match fmt:
            case b'commit' : obj=GitCommit(data)
            case b'tree' : obj=GitTree(data)
            case b'tag' : obj=GitTag(data)
            case b'blob' : obj=GitBlob(data)
            case _: raise Exception(f"Unknown type {fmt}!")

        return GitObject.object_write(obj, repo)

    @staticmethod
    def kvlm_parse(raw, start=0, dct=None):
        return kvlm_parse(raw, start=start, dct=dct)

    @staticmethod
    def kvlm_serialize(kvlm):
        return kvlm_serialize(kvlm)


def object_hash(fd, fmt, repo=None):
    """Compatibility wrapper for hashing objects."""
    return GitBlob.object_hash(fd, fmt, repo)


def kvlm_parse(raw, start=0, dct=None):
    if dct is None:
        dct = {}

    separator = raw.find(b'\n\n', start)
    header_end = separator if separator >= 0 else len(raw)
    header = raw[start:header_end]
    message = raw[separator+2:] if separator >= 0 else b''

    current_key = None
    for line in header.split(b'\n'):
        if not line:
            continue
        if line.startswith(b' '):
            if current_key is not None:
                old_value = dct[current_key]
                if isinstance(old_value, list):
                    old_value[-1] = old_value[-1] + b'\n' + line[1:]
                else:
                    dct[current_key] = old_value + b'\n' + line[1:]
            continue

        spc = line.find(b' ')
        if spc < 0:
            continue
        key = line[:spc]
        value = line[spc+1:]
        current_key = key
        if key in dct:
            if isinstance(dct[key], list):
                dct[key].append(value)
            else:
                dct[key] = [dct[key], value]
        else:
            dct[key] = value

    dct[None] = message
    return dct


def kvlm_serialize(kvlm):
    ret = b''

    for key, value in kvlm.items():
        if key is None:
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            lines = item.split(b'\n')
            ret += key + b' ' + lines[0]
            for continuation in lines[1:]:
                ret += b'\n ' + continuation
            ret += b'\n'

    ret += b'\n' + kvlm.get(None, b'')
    return ret


class GitTree(GitObject):
    fmt = b'tree'

    def init(self):
        self.entries = []

    def deserialize(self, data):
        self.entries = []
        position = 0
        while position < len(data):
            spc = data.find(b' ', position)
            nul = data.find(b'\x00', spc)
            if spc < 0 or nul < 0 or nul + 21 > len(data):
                raise Exception("Malformed tree object")
            mode = data[position:spc]
            name = data[spc+1:nul]
            sha = data[nul+1:nul+21].hex().encode("ascii")
            self.entries.append((mode, name, sha))
            position = nul + 21

    def serialize(self, repo=None):
        return b''.join(
            mode + b' ' + name + b'\x00' + bytes.fromhex(sha.decode("ascii"))
            for mode, name, sha in self.entries
        )


class GitTag(GitObject):
    fmt = b'tag'

    def init(self):
        self.kvlm = {}

    def deserialize(self, data):
        self.kvlm = kvlm_parse(data)

    def serialize(self, repo=None):
        return kvlm_serialize(self.kvlm)


class GitCommit(GitObject):
    fmt=b'commit'

    def deserialize(self, data):
        self.kvlm = kvlm_parse(data)

    def serialize(self, repo=None):
        return kvlm_serialize(self.kvlm)

    def init(self):
        self.kvlm = dict()


if __name__ == "__main__":
    main()