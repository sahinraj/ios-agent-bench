"""Stand in for xcodebuild and xcrun in test_evaluate.py.

The answers depend on the Swift source being built, and on words in the `mode` file
beside this script. Every call is added to the `calls` file.
"""
import json
import pathlib
import shutil
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
FIXTURES = pathlib.Path((HERE / "fixtures-path").read_text())
PHONE = "com.apple.CoreSimulator.SimDeviceType.iPhone-17"
RUNTIMES = [
    {"identifier": "com.apple.CoreSimulator.SimRuntime.iOS-" + version.replace(".", "-"),
     "version": version, "buildversion": build, "isAvailable": True,
     "supportedDeviceTypes": [
         {"identifier": PHONE, "productFamily": "iPhone"},
         {"identifier": "com.apple.CoreSimulator.SimDeviceType.iPad", "productFamily": "iPad"}]}
    for version, build in (("26.5", "23F77"), ("26.2", "23C54"))]


def value(args, option):
    return args[args.index(option) + 1]


def source():
    return "".join(p.read_text() for p in sorted(pathlib.Path("Sources").rglob("*.swift")))


def xcodebuild(args, mode):
    if args == ["-version"]:
        print("Xcode 26.6\nBuild version 17F113")
        return 0
    code = source()
    if args[0] == "build-for-testing":
        if "HANG-BUILD" in code:
            time.sleep(60)
        return 65 if "BUILD-ERROR" in code else 0
    if "HANG-TEST" in code:
        time.sleep(60)
    if "NO-REPORT" in code:
        return 65
    broken = "private var position" in code or "tests-fail" in mode
    bundle = pathlib.Path(value(args, "-resultBundlePath"))
    bundle.mkdir()
    shutil.copy(FIXTURES / ("starter" if broken else "reference") / "results.json", bundle)
    return 65 if broken else 0


def xcrun(args, mode):
    if args == ["--sdk", "iphonesimulator", "--show-sdk-version"]:
        print("26.4" if "other-sdk" in mode else "26.5")
    elif args == ["swift", "--version"]:
        print("Apple Swift version 6.3 (swiftlang-6.3)")
    elif args[:3] == ["simctl", "list", "runtimes"]:
        print(json.dumps({"runtimes": RUNTIMES[:1] if "no-runtime" in mode else RUNTIMES}))
    elif args[:2] == ["simctl", "create"]:
        if "no-simulator" in mode:
            return 1
        print(f"SIMULATOR-{(HERE / 'calls').read_text().count('simctl create')}")
    elif args[:2] == ["simctl", "bootstatus"]:
        return int("no-boot" in mode)
    elif args[0] == "xcresulttool":
        print((pathlib.Path(value(args, "--path")) / "results.json").read_text())
    elif args[:2] not in (["simctl", "shutdown"], ["simctl", "delete"]):
        sys.exit(f"unexpected command {args}")
    return 0


if __name__ == "__main__":
    name, arguments = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
    with (HERE / "calls").open("a") as calls:
        calls.write(" ".join([name, *arguments]) + "\n")
    tool = {"xcodebuild": xcodebuild, "xcrun": xcrun}[name]
    sys.exit(tool(arguments, (HERE / "mode").read_text().split()))
