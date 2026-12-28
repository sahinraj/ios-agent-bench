"""Validate benchmark task manifests offline, using only the standard library.

    python3 schema/validate.py tasks/list-identity/task.json
    python3 schema/validate.py --digest tasks/list-identity/starter

task.schema.json defines the shape. This file adds the checks a schema cannot
express, such as symlinks, overlap with grading material and the starter digest.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import stat
import sys

SCHEMA = json.loads(pathlib.Path(__file__).with_name("task.schema.json").read_text("utf-8"))
REPOSITORY = pathlib.Path(__file__).resolve().parents[1]
MAX_FILE_BYTES = 1 << 20
SAFE_PATH = SCHEMA["$defs"]["path"]["pattern"]
KEYWORDS = {
    "$ref", "const", "enum", "type", "description", "pattern", "maxLength", "minimum",
    "maximum", "minItems", "maxItems", "uniqueItems", "items", "required", "properties",
    "additionalProperties", "$schema", "$defs", "title",
}
# type() rather than isinstance, because Python counts True as an integer.
TYPES = {"object": dict, "array": list, "string": str, "integer": int}


def shape_errors(value, rule, name):
    """Yield (field, reason) for the JSON Schema keywords the manifest schema uses."""
    unsupported = set(rule) - KEYWORDS
    if unsupported:
        raise NotImplementedError(f"schema keywords {sorted(unsupported)}")
    if "$ref" in rule:
        rule = SCHEMA["$defs"][rule["$ref"].rsplit("/", 1)[1]]
    if "const" in rule and (type(value) is not type(rule["const"]) or value != rule["const"]):
        yield name, f"must be {json.dumps(rule['const'])}"
    if "enum" in rule and value not in rule["enum"]:
        yield name, f"must be one of {', '.join(rule['enum'])}"
    if "type" not in rule:
        return
    if type(value) is not TYPES[rule["type"]]:
        yield name, f"must be of type {rule['type']}"
    elif rule["type"] == "integer":
        if value < rule.get("minimum", value):
            yield name, f"must be at least {rule['minimum']}"
        if value > rule.get("maximum", value):
            yield name, f"must be at most {rule['maximum']}"
    elif rule["type"] == "string":
        if len(value) > rule.get("maxLength", len(value)):
            yield name, f"must have at most {rule['maxLength']} characters"
        elif "pattern" in rule and not re.fullmatch(rule["pattern"], value):
            hint = f" ({rule['description']})" if "description" in rule else ""
            yield name, f"{value!r} must match {rule['pattern']}{hint}"
    elif rule["type"] == "array":
        if len(value) < rule.get("minItems", 0):
            yield name, f"must have at least {rule['minItems']} item"
        if len(value) > rule.get("maxItems", len(value)):
            yield name, f"must have at most {rule['maxItems']} items"
        if rule.get("uniqueItems"):
            for index, item in enumerate(value):
                if item in value[:index]:
                    yield name, f"duplicate {item!r}"
        for item in value if "items" in rule else ():
            yield from shape_errors(item, rule["items"], name)
    else:
        prefix = name + "." if name else ""
        for key in rule["required"]:
            if key not in value:
                yield prefix + key, "is required"
        for key, item in value.items():
            if key in rule["properties"]:
                yield from shape_errors(item, rule["properties"][key], prefix + key)
            else:
                yield prefix + key, "is an unknown field"


def locate(root, relative, directory):
    """Return (path, reason), refusing a symlink at any step below root."""
    path = root
    for part in relative.split("/"):
        path = path / part
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return None, f"{relative!r} does not exist"
        mode = info.st_mode
        if stat.S_ISLNK(mode):
            return None, f"{relative!r} goes through a symlink"
    if directory and not stat.S_ISDIR(mode):
        return None, f"{relative!r} must be a directory"
    if not directory and not stat.S_ISREG(mode):
        return None, f"{relative!r} must be a regular file"
    if not directory and mode & 0o111:
        return None, f"{relative!r} is executable"
    if not directory and info.st_size > MAX_FILE_BYTES:
        return None, f"{relative!r} is larger than {MAX_FILE_BYTES} bytes"
    return path, None


def scan(root):
    """Return ({relative name: path}, reasons) for every regular file under root."""
    files, reasons, seen = {}, [], {}
    pending = [root]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            name = path.relative_to(root).as_posix()
            info = path.lstat()
            mode = info.st_mode
            twin = seen.setdefault(name.casefold(), name)
            if twin != name:
                reasons.append(f"{name!r} collides with {twin!r} when case is ignored")
            if not re.fullmatch(SAFE_PATH, name):
                reasons.append(f"{name!r} has a hidden or unsupported name")
            if stat.S_ISLNK(mode):
                reasons.append(f"{name!r} is a symlink")
            elif stat.S_ISDIR(mode):
                pending.append(path)
            elif not stat.S_ISREG(mode):
                reasons.append(f"{name!r} is not a regular file")
            elif mode & 0o111:
                reasons.append(f"{name!r} is executable")
            elif info.st_size > MAX_FILE_BYTES:
                reasons.append(f"{name!r} is larger than {MAX_FILE_BYTES} bytes")
            else:
                files[name] = path
    return files, reasons


def digest(files):
    listing = "".join(
        f"{hashlib.sha256(files[name].read_bytes()).hexdigest()}  {name}\n"
        for name in sorted(files))
    return "sha256:" + hashlib.sha256(listing.encode()).hexdigest()


def starter_digest(root):
    files, reasons = scan(pathlib.Path(root))
    if reasons:
        raise ValueError("; ".join(reasons))
    return digest(files)


def overlaps(first, second):
    """True when the paths are equal or one contains the other, ignoring case."""
    a, b = first.casefold().split("/"), second.casefold().split("/")
    return all(x == y for x, y in zip(a, b))


def declared_tests(source):
    """Return Suite/test names whose function sits inside that suite's braces."""
    noise = r'"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*[\s\S]*?\*/'
    source = re.sub(noise, " ", source)
    found = set()
    for suite in re.finditer(r"\b(?:class|struct|actor|enum|extension)\s+(\w+)[^{}]*\{", source):
        depth, end = 1, suite.end()
        while depth and end < len(source):
            depth += {"{": 1, "}": -1}.get(source[end], 0)
            end += 1
        for test in re.finditer(r"\bfunc\s+(\w+)\s*\(", source[suite.end():end]):
            found.add(f"{suite[1]}/{test[1]}")
    return found


def content_errors(task, manifest, usable):
    """Yield (field, reason) for checks that need the task's files."""
    def ok(*names):
        return usable.issuperset(names)

    if ok("id") and manifest["id"] != task.name:
        yield "id", f"must match its directory, {task.name!r}"
    # The SDK and runtime are not compared: a newer SDK can build for an older runtime.
    for name in ("minimumSDK", "simulatorRuntime"):
        if ok("minimumOS", name):
            oldest, other = (tuple(map(int, manifest[n].split("."))) for n in ("minimumOS", name))
            if oldest > other:
                yield "minimumOS", f"is newer than {name}"

    for exported in ("prompt", "starter"):
        if ok(exported) and overlaps(manifest[exported], "task.json"):
            yield exported, "overlaps the manifest"
        for private in ("grader", "reference"):
            if ok(exported, private) and overlaps(manifest[exported], manifest[private]):
                yield exported, f"overlaps {private}"
                yield private, f"overlaps {exported}"

    trees = {}
    for name in ("prompt", "starter", "grader", "reference"):
        if not ok(name):
            continue
        path, reason = locate(task, manifest[name], directory=name != "prompt")
        if reason:
            yield name, reason
        elif name != "prompt":
            trees[name], reasons = scan(path)
            for reason in reasons:
                yield name, reason

    if "starter" in trees:
        if ok("starterDigest"):
            actual = digest(trees["starter"])
            if manifest["starterDigest"] != actual:
                yield "starterDigest", f"does not match the starter, which is {actual}"
        if ok("editable"):
            folded = [name.casefold() for name in manifest["editable"]]
            for index, name in enumerate(manifest["editable"]):
                if folded[index] in folded[:index]:
                    yield "editable", f"duplicate {name!r} when case is ignored"
                if name not in trees["starter"]:
                    yield "editable", f"{name!r} is not in the starter"
    if "grader" in trees and ok("requiredTests"):
        declared = set()
        for name, path in trees["grader"].items():
            if name.endswith(".swift"):
                declared |= declared_tests(path.read_text("utf-8", errors="replace"))
        for name in manifest["requiredTests"]:
            if name not in declared:
                yield "requiredTests", f"{name!r} is not declared in the grader"


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        names = [name for name, _ in pairs]
        raise ValueError(f"repeated key {max(names, key=names.count)!r}")
    return result


def refuse_constant(name):
    raise ValueError(f"{name} is not a JSON number")


def linked_parent(task):
    """Return the first symlink between a task directory and this repository, if it is inside.

    Links at or above the repository are the machine's own, such as /tmp on a Mac.
    """
    parts, links = task.parts, []
    if ".." in parts:  # The path may enter the repository and leave it again.
        end = len(parts) - parts[::-1].index("..")
        task = pathlib.Path(*parts[:end]).resolve().joinpath(*parts[end:])
    for folder in task.parents:
        if folder.samefile(REPOSITORY):
            return links[0] if links else None
        if folder.is_symlink():
            links.append(folder)
    return None


def inspect(path):
    """Return (manifest, errors). The manifest is None unless it is a JSON object."""
    path = pathlib.Path(path).absolute()
    try:
        if path.parent.is_symlink():
            return None, ["task.json: its task directory is a symlink"]
        _, reason = locate(path.parent, path.name, directory=False)
        if reason:
            return None, [f"task.json: {reason}"]
        link = linked_parent(path.parent)
        if link:
            return None, [f"task.json: {link.name!r} above its task directory is a symlink"]
        manifest = json.loads(path.read_bytes().decode("utf-8"),
                              object_pairs_hook=unique_keys, parse_constant=refuse_constant)
        if type(manifest) is not dict:
            return None, ["task.json: must be a JSON object"]
        errors = list(shape_errors(manifest, SCHEMA, ""))
        broken = {name.split(".")[0] for name, _ in errors}
        errors += content_errors(path.parent, manifest, set(manifest) - broken)
    except (OSError, ValueError, RecursionError) as error:
        return None, [f"task.json: cannot be read: {error}"]
    return manifest, [f"{name}: {reason}" for name, reason in errors]


def check(path):
    """Return a list of 'field: reason' strings, empty when the manifest is valid."""
    return inspect(path)[1]


def check_all(paths, accepted=lambda path, manifest: None):
    """Check several manifests and refuse one task id used twice."""
    errors, owners = [], {}
    for path in paths:
        manifest, found = inspect(path)
        if not found:
            first = owners.setdefault(manifest["id"], path)
            # Naming one file twice is harmless. Two files with one id is not.
            if not os.path.samefile(first, path):
                found = [f"id: duplicate task id, also used by {first}"]
        if not found:
            accepted(path, manifest)
        errors += [f"{path}: {error}" for error in found]
    return errors


def main():
    parser = argparse.ArgumentParser(description="Validate benchmark task manifests.")
    parser.add_argument("manifests", nargs="*", metavar="task.json")
    parser.add_argument("--digest", metavar="STARTER", help="print a starter digest and exit")
    args = parser.parse_args()
    if args.digest:
        try:
            print(starter_digest(args.digest))
        except (OSError, ValueError) as error:
            sys.exit(f"{args.digest}: {error}")
        return
    if not args.manifests:
        parser.error("name at least one task.json")
    errors = check_all(args.manifests, lambda path, manifest: print(
        f"ok {manifest['id']} revision {manifest['revision']}"))
    if errors:
        sys.exit("\n".join(errors))


if __name__ == "__main__":
    main()
