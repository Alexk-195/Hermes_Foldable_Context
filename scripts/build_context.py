#!/usr/bin/env python3
# @file_purpose Basic functionality for building context. Classes Context and FileDirInfo
# @keywords Context FileDirInfo git branch purpose frontmatter file listing
import os
import subprocess

# Recursive structure for collecting folders and files into
class FileDirInfo:
    def __init__(self):
        self.purpose = "" # put a string here if needed
        self.source_path = "" # path of source file or directory relative to parent
        self.children = [] # Children of type FileDirInfo
        self.type = "folder" # currently only "file" or "folder"
        self.parent = None # Parent instance of FileDirInfo
        self.frontmatter = None # If any, this will be dict of keywords and values
    
    def lines(self):
        r = []
        p=self.purpose
        if p is None:
            p = ""
        r.append(self.type+":"+self.source_path + ":" + p)
        return r
    
    def print(self):
        ll = self.lines()
        for l in ll:
            print(l)


class Context:
    """Generic context utilities for AI coding agents."""

    def __init__(self):
        """Initialize Context with configuration constants."""
        # File sampling configuration
        self.default_sample_size = 2048
        
        # ASCII text detection thresholds
        self.ascii_tab_range = (9, 13)  # Tab, newline, etc.
        self.ascii_printable_range = (32, 126)  # Printable ASCII range
        self.ascii_printable_threshold = 0.90  # fraction of printable bytes required
        
        # File purpose search configuration
        # Non-ASCII ranges that still count as plain text: Latin-1 symbols (e.g. section sign),
        # general punctuation (en/em dash, bullet, ellipsis), arrows, box drawing, block elements, geometric shapes.
        self.text_unicode_ranges = [(0x00A0, 0x00FF), (0x2010, 0x2027), (0x2030, 0x205E),
                                    (0x2190, 0x21FF), (0x2500, 0x25FF)]
        self.max_lines_to_search = 50
        # Ticket directory
        self.ticket_dir="./tickets"
        self.large_file_limit_bytes = 20 * 1024  # files above this get a "Large file" hint
        self.important_files = ["README.md", "CONTRIBUTING.md", "MEMORIES.md"]
        self.hints = []
        self.extensions_purpose_first_line = [".md",".adoc",".txt"]
        
    def list_important_files(self):
        """Print each important file with its title (first line), without dumping its content."""
        if not self.is_cwd_same_as_script_location():
            print("SEVERE ERROR happened: Please run this script from its own directory.")
            return 1

        for f in self.important_files:
            if not os.path.exists(f):
                print(f"SEVERE ERROR happened: important file {f} is missing.")
                return 1
            title = self.get_first_line_from_file(f).lstrip("# ").strip()
            print(self._format_file_entry(f, title))

        return 0

    def add_hint(self, s):
        self.hints.append(s)

    def _format_file_entry(self, filepath, comment=None):
        """Format a file entry with optional comment.

        Args:
            filepath: Path to the file to format
            comment: Optional comment text to append after the file path

        Returns:
            Formatted string like "`{filepath}`" or "`{filepath}`: {comment}"
        """
        if comment:
            return f"`{filepath}`: {comment}"
        else:
            return f"`{filepath}`"


    def context_scope(self):
        """Determine the context scope based on invocation environment."""
        # Currently using env variable CONTEXT_SCOPE to determine the scope
        scope = os.environ.get('CONTEXT_SCOPE')
        if scope:
            return scope
        

    def is_ascii_text_file(self, filepath, sample_size=None):
        """Check if a file is an ASCII text file by sampling bytes.

        Args:
            filepath: Path to the file to check
            sample_size: Number of bytes to read from the beginning (uses default if None)

        Returns:
            True if the file appears to be ASCII text, False otherwise
        """
        if sample_size is None:
            sample_size = self.default_sample_size
            
        if not os.path.exists(filepath) or os.path.isdir(filepath):
            return False

        try:
            with open(filepath, 'rb') as f:
                chunk = f.read(sample_size)

            if not chunk:
                return True  # Empty file is considered text

            # Check for null bytes (common in binary files)
            if b'\x00' in chunk:
                return False

            # Check if most bytes are printable ASCII
            tab_min, tab_max = self.ascii_tab_range
            printable_min, printable_max = self.ascii_printable_range
            printable_count = sum(1 for b in chunk if (tab_min <= b <= tab_max) or (printable_min <= b <= printable_max))
            # Also accept common typographic / diagram characters (em dash, arrows, box drawing, ...)
            # as printable text: count the UTF-8 bytes of whitelisted characters.
            printable_count += sum(len(ch.encode('utf-8')) for ch in chunk.decode('utf-8', errors='ignore')
                                   if any(lo <= ord(ch) <= hi for lo, hi in self.text_unicode_ranges))
            ascii_ratio = printable_count / len(chunk)
            if (ascii_ratio > 0.6 and ascii_ratio < self.ascii_printable_threshold):
                self.add_hint(f"{filepath} is detected as mostly ASCII but has a significant portion of non-printable characters. Consider checking its content or purpose.")
            return ascii_ratio > self.ascii_printable_threshold

        except (PermissionError, IOError):
            return False

    def get_current_git_branch_name(self):
        try:
            # 'git rev-parse --abbrev-ref HEAD' returns the branch name
            # without "heads/" prefix, and 'HEAD' is a symbolic ref to the current branch.
            branch_name = subprocess.check_output(
                ['git', 'rev-parse', '--abbrev-ref', 'HEAD'],
                text=True,  # Decode output as text (UTF-8 by default)
                stderr=subprocess.PIPE # Don't print errors to console if git is not found
            ).strip()
            return branch_name
        except subprocess.CalledProcessError as e:
            # This occurs if the git command fails (e.g., not a git repo, git not installed)
            print(f"Error getting git branch: {e}")
            print(f"Stderr: {e.stderr}")
            return None
        except FileNotFoundError:
            # This occurs if the 'git' command itself is not found in the system's PATH
            print("Error: 'git' command not found. Is Git installed and in your PATH?")
            return None
    

    def get_file_purpose(self, fn) -> FileDirInfo :

        fd = FileDirInfo()
        # Check if it's a directory first
        fd.source_path = fn
        fd.purpose = ""

        if os.path.isdir(fn):
            fd.type = "folder"
            # .skip_for_context wins over .folder_purpose.md: the folder is not listed at all.
            fnp_ignore = os.path.join(fn, ".skip_for_context")
            if os.path.exists(fnp_ignore):
                return None

            fnp = os.path.join(fn,".folder_purpose.md")
            if os.path.exists(fnp):
                fd.purpose = self.get_first_line_from_file(fnp)
                return fd

            else:
                self.add_hint(f"{fn}: Missing purpose. Add file .folder_purpose.md to that folder")

            return fd

        fd.type = "file"
        fd.purpose = ""
        is_ascii = self.is_ascii_text_file(fn)
        if is_ascii:
            fd.frontmatter = self.extract_frontmatter_fields_as_dictionary(fn)
            suffix_tuple = tuple(self.extensions_purpose_first_line)
            if fn.endswith(suffix_tuple):
                fd.purpose = self.get_first_line_from_file(fn)
            else:
                fd.purpose = self.get_purpose_tag_from_file(fn)

        if fd.purpose == "":
            fnp = fn+".file_purpose"
            if os.path.exists(fnp):
                fd.purpose = self.get_first_line_from_file(fnp)

        if fd.purpose == "" and is_ascii:
            self.add_hint(f"{fn}: Missing purpose. Add tag @file_purpose to the file or add extra file with added extension '.file_purpose'")

        # Check file size and add hint if above large_file_limit_bytes
        try:
            file_size = os.path.getsize(fn)
            # Ticket files and their side files are not size-checked.
            in_tickets = os.path.normpath(fn).startswith(os.path.normpath(self.ticket_dir) + os.sep)
            if file_size > self.large_file_limit_bytes and not in_tickets:
                size_kb = file_size / 1024
                self.add_hint(f"{fn}: Large file ({size_kb:.1f}KB) - consider breaking into smaller files or adding extra file with added extension '.skip_for_context'")
        except (OSError, IOError):
            pass

        return fd


    def get_first_line_from_file(self, f):
        """
        Return first line of a file
        """
        with open(f, 'r', encoding='utf-8') as file:
            first_line = file.readline()
            if not first_line:
                return ""
            return first_line.strip()


    def get_purpose_tag_from_file(self, f):
        """
        Read up to max_lines_to_search lines of a file and search for @file_purpose or \\file_purpose tag in comments.
        If found, return the filename and the purpose text.
        """
        purpose = ""
        with open(f, 'r', encoding='utf-8') as file:
            for line_num, line in enumerate(file, 1):
                if line_num > self.max_lines_to_search:
                    break
                if line:
                    # Search for @file_purpose or \file_purpose tags
                    if "@file_purpose" in line:
                        purpose = line.split("@file_purpose", 1)[1].strip()
                    elif "\\file_purpose" in line:
                        purpose = line.split("\\file_purpose", 1)[1].strip()
        return purpose


    def git_ignored(self, dirpath, names, is_dir):
        """Return the subset of names (entries of dirpath) that git ignores (.gitignore, info/exclude, global).

        One `git check-ignore --stdin` call per directory. Without git or outside a repository nothing is ignored.
        Directories get a trailing slash so patterns like `/build/` match.
        """
        if not names:
            return set()
        paths = [os.path.join(dirpath, n) + ("/" if is_dir else "") for n in names]
        try:
            r = subprocess.run(['git', 'check-ignore', '--stdin'], input="\n".join(paths) + "\n",
                               capture_output=True, text=True, check=False)
        except OSError:
            return set()
        if r.returncode not in (0, 1):  # 128 = not a repository / error
            return set()
        hit = {line.rstrip("/") for line in r.stdout.splitlines()}
        return {n for n, p in zip(names, paths) if p.rstrip("/") in hit}

    def list_file_recursive(self, path:str, fdi: FileDirInfo,  exclude_files):
        for dirpath, dirnames, filenames in os.walk(path):
            # Skip git-ignored paths: they are neither listed nor hinted (ticket 2981, A12).
            ignored_dirs = self.git_ignored(dirpath, dirnames, True)
            ignored_files = self.git_ignored(dirpath, filenames, False)
            dirnames[:] = [d for d in dirnames if d not in ignored_dirs]
            filenames[:] = [f for f in filenames if f not in ignored_files]
            dirnames[:] = [d for d in dirnames if d not in exclude_files and not any(d.endswith(e) for e in exclude_files)]
            filenames[:] = [d for d in filenames if d not in exclude_files and not any(d.endswith(e) for e in exclude_files)]
            
            fnp_ignore = os.path.join(dirpath, ".skip_for_context")
            if os.path.exists(fnp_ignore):
                dirnames[:] = []  # skip the whole subtree, not just this folder's own files
                continue


            for dirname in dirnames:
                path = os.path.join(dirpath, dirname)
                fd = self.get_file_purpose(path)
                if fd is not None:
                    fdi.children.append(fd)

            for filename in filenames:
                if filename==".folder_purpose.md" or filename.endswith((".file_purpose", ".skip_for_context")):
                    continue
                file_path = os.path.join(dirpath, filename)
                if os.path.exists(file_path + ".skip_for_context"):
                    continue  # per-file marker: <file>.skip_for_context
                fd = self.get_file_purpose(file_path)
                fdi.children.append(fd)

    def list_files_in_directories(self, dir:str, exclude_files=None):
        """List files below a directory

        Args:
            dir: directory
            exclude_files: List of patterns to exclude
        """
        if exclude_files is None:
            exclude_files = []

        fd_root = FileDirInfo()
        fd_root.type = "folder"
        fd_root.source_path = dir
        self.list_file_recursive(dir, fd_root, exclude_files)

        sorted_files = sorted(fd_root.children, key=lambda f: f.source_path)
        for f in sorted_files:
            f.print()
        return fd_root
    

    def is_cwd_same_as_script_location(self):
        """Check that the cwd is the repo root.

        The repo root is found by walking up from this file until a ``.git`` entry
        (directory, or file in a git worktree) exists, so the same module works wherever
        it lives (``.claude/skills/orientation/``, ``scripts/``, ...). The context*.py
        scripts resolve important_files relative to the cwd, so they must run from the root.
        """
        d = os.path.dirname(os.path.realpath(__file__))
        while True:
            if os.path.exists(os.path.join(d, ".git")):
                return os.path.realpath(os.getcwd()) == d
            parent = os.path.dirname(d)
            if parent == d:
                return False
            d = parent

    def print_tickets_by_folder(self, title, subfolder):
        # Print open tickets in markdown style.
        print(f"## {title} \n")
        tickets_dir = os.path.join(self.ticket_dir,subfolder)

        fd_root = FileDirInfo()
        fd_root.type = "folder"
        fd_root.source_path = tickets_dir
        self.list_file_recursive(tickets_dir, fd_root, getattr(self, "ticket_excludes", []))
        if len(fd_root.children) == 0:
            print("There are currently no Tickets.")
        else:
            sorted_tickets = sorted(fd_root.children, key=lambda t: t.source_path)
            for ticket_file in sorted_tickets:
                ticket_file.print()
        print("")

    def extract_frontmatter_fields_as_dictionary(self, filepath):
        """Extract frontmatter fields from a markdown file as a dictionary.

        Args:
            filepath: Path to the markdown file
        Returns:
            Dictionary of frontmatter fields and their values
        """
        frontmatter = {}
        if not os.path.exists(filepath):
            return frontmatter
        line_cnt = int(0)
        try:
            with open(filepath, 'r', encoding='utf-8') as file:
                in_frontmatter = False
                for line in file:
                    line_cnt+=1
                    if line_cnt > 5 and not in_frontmatter:
                        return frontmatter
                    line = line.strip()                    
                    if line == '---':
                        if not in_frontmatter:
                            in_frontmatter = True
                        else:
                            break  # End of frontmatter
                    elif in_frontmatter:
                        if ':' in line:
                            key, value = line.split(':', 1)
                            frontmatter[key.strip()] = value.strip()
            return frontmatter
        except (UnicodeDecodeError, PermissionError):
            return frontmatter

    def print_hints(self, title):
        if len(self.hints) > 0:
            print(title)
            for h in self.hints:
                print(h)
