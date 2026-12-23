"""Drive one Claude Code session to its end and log when it went.

Usage: python3 drive.py <exit|sighup|ptyclose|p> <tag>. A tag ending in
"env10" sets CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS=10000; any other tag
removes it. SESSIONEND_OUT names the run's folder, which matrix.sh makes.
The interactive modes run claude on a pty, accept the workspace-trust dialog
for the empty `proj` folder if it shows, send one trivial prompt, and then end
the session by /exit, by SIGHUP to claude, or by closing the pty master.
"""

import os, pty, re, select, signal, subprocess, sys, time

OUT = os.environ["SESSIONEND_OUT"]
mode, tag = sys.argv[1], sys.argv[2]
env = dict(os.environ, RUNTAG=tag)
if tag.endswith("env10"):
    env["CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS"] = "10000"
else:
    env.pop("CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS", None)


def ms():
    return int(time.time() * 1000)


def log(m):
    with open(OUT + "/log.txt", "a") as f:
        f.write(f"{m} {ms()} tag={tag}\n")


cmd = ["claude", "--setting-sources", "project", "--settings", OUT + "/hooks-settings.json"]
os.chdir(OUT + "/proj")
if mode == "p":
    log("TRIGGER-p-launch")
    subprocess.run(
        cmd + ["-p", "Reply with OK."],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    log("EXIT-p-returned")
    sys.exit()
pid, fd = pty.fork()
if pid == 0:
    os.execvpe("claude", cmd, env)
import fcntl, struct, termios  # noqa: E402

fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
buf = b""


def pump(t):
    global buf
    end = time.time() + t
    while time.time() < end:
        r, _, _ = select.select([fd], [], [], 0.2)
        if r:
            try:
                d = os.read(fd, 65536)
            except OSError:
                return False
            if not d:
                return False
            buf += d
    return True


pump(8)
txt = re.sub(rb"\x1b\[[0-9;?]*[a-zA-Z]", b"", buf).decode("utf8", "ignore")
if re.search("trust", txt, re.I):
    log("TRUST-PROMPT-ACCEPTED")
    os.write(fd, b"\x1b[B")
    pump(1)
    os.write(fd, b"\r")
    buf = b""
    pump(8)
os.write(fd, b"Reply with OK.\r")
pump(12)
log("TRIGGER-" + mode)
if mode == "exit":
    os.write(fd, b"/exit\r")
elif mode == "sighup":
    os.kill(pid, signal.SIGHUP)
elif mode == "ptyclose":
    os.close(fd)
t0 = time.time()
while time.time() - t0 < 20:
    try:
        r, _, _ = select.select([fd], [], [], 0.2) if mode != "ptyclose" else ([], 0, 0)
        if r:
            try:
                os.read(fd, 65536)
            except OSError:
                pass
        p, st = os.waitpid(pid, os.WNOHANG)
        if p:
            log(f"EXIT-claude-reaped status={st}")
            break
        if mode == "ptyclose":
            time.sleep(0.2)
    except ChildProcessError:
        break
else:
    # claude did not exit within 20 seconds: stop it, so no session is left running.
    log("CLAUDE-STILL-RUNNING-KILLED")
    try:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    except (ProcessLookupError, ChildProcessError):
        pass
