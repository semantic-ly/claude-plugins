# Windows Cowork check

Thank you for testing the Semantic.ly plugin in Cowork on Windows. This
check finds out how the plugin's hooks can tell a Cowork task from a Claude
Code session on Windows. It takes about 20 minutes. You send back one log
file and one transcript.

## Before you start

- Install [Git for Windows](https://git-scm.com/download/win). Claude runs
  the plugin's hooks through Git Bash.
- Do not run `semanticly login`, and do not set `SEMANTICLY_TOKEN`. While
  you are signed out, the plugin's hooks send nothing to Semantic.ly.
- Do not create a `.semanticly` file anywhere on this computer.

## 1. Add the probe

The probe is a short script. It writes one log file and sends nothing.

1. In Git Bash, run `mkdir -p ~/semanticly-probe`. The folder `~` is your
   user folder, `%USERPROFILE%`.
2. In the same Git Bash window, paste all of the lines below, from `cat` to
   `EOF`, and press Enter. Paste with Shift+Insert or a right-click. This
   writes `~/semanticly-probe/probe.sh`
   (`%USERPROFILE%\semanticly-probe\probe.sh`). Do not save the script with
   Notepad or another editor, because Windows line endings break it.

   ```bash
   cat > ~/semanticly-probe/probe.sh <<'EOF'
   #!/usr/bin/env bash
   # Throwaway probe for the Windows Cowork check. Writes the names of the
   # CLAUDE* variables and three values: CLAUDE_PROJECT_DIR, the working
   # directory and the payload's transcript_path. Prints nothing.
   log="$HOME/semanticly-probe/log.txt"
   payload="$(cat)"
   {
     printf 'event %s %s\n' "$1" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
     printf 'CLAUDE_PROJECT_DIR=%s\n' "${CLAUDE_PROJECT_DIR-<unset>}"
     printf 'PWD=%s\n' "$PWD"
     printf '%s\n' "$payload" | grep -o '"transcript_path": *"[^"]*"'
     compgen -e | grep '^CLAUDE' | sed 's/^/name /'
   } >>"$log" 2>&1
   exit 0
   EOF
   ```

3. Open `%USERPROFILE%\.claude\settings.json`, or create it, and add this
   `hooks` key. If the file already has a `hooks` key, add the two entries
   to it. Each entry sends anything the probe prints, errors included, to
   the log, so nothing from the probe reaches Claude.

   ```json
   {
     "hooks": {
       "SessionStart": [{"hooks": [{"type": "command",
         "command": "bash \"$HOME/semanticly-probe/probe.sh\" SessionStart >>\"$HOME/semanticly-probe/log.txt\" 2>&1 || true"}]}],
       "UserPromptSubmit": [{"hooks": [{"type": "command",
         "command": "bash \"$HOME/semanticly-probe/probe.sh\" UserPromptSubmit >>\"$HOME/semanticly-probe/log.txt\" 2>&1 || true"}]}]
     }
   }
   ```

## 2. Run one Cowork task

1. Close every other Claude Code session, in a terminal, in VS Code and on
   the desktop app's Code tab. Keep them closed until you finish part 4,
   apart from the one session part 3 starts. The log then holds the Cowork
   task's lines first.
2. Add the plugin and connect Semantic.ly, as steps 1 to 3 of "Cowork" in
   the plugin's README say.
3. Start a new task and type `Say hello.`
4. Close the task.
5. Open `%USERPROFILE%\semanticly-probe\log.txt` in Notepad. If the file is
   missing or empty, the Cowork task ran no probe. Note that, and go on to
   part 3.

## 3. Run one Claude Code session

Skip this part if Claude Code is not installed on this computer.

1. Open PowerShell in your user folder and run `claude`.
2. Type `Say hello.`, then type `/exit`.

## 4. Send back

Replace your Windows user name with `<user>` everywhere in what you send.

- `~/semanticly-probe/log.txt` (`%USERPROFILE%\semanticly-probe\log.txt`)
- The file that the Cowork task's `transcript_path` line names. You ran the
  Cowork task first, so its lines come first in the log, and its
  `transcript_path` line is the first one. Skip this if the Cowork task ran
  no probe. If the file is not on this computer, say so
- Your Windows version, your Claude desktop app version and, if you ran
  part 3, the output of `claude --version`
- Whether the Cowork task showed a message from Semantic.ly when it
  started, and its text
- Anything that failed, with its text

Read the transcript before you send it, and remove your name, your email
address and any line you would not share.

## 5. Clean up

Delete `~/semanticly-probe` (`%USERPROFILE%\semanticly-probe`), and remove
the two `hooks` entries you added to `%USERPROFILE%\.claude\settings.json`.
