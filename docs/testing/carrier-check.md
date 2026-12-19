# Carrier check

This check finds out whether Claude reads the Semantic.ly server's own
instructions in a chat. It takes about fifteen minutes. Run part 1 in Claude
Code, then part 2 on the web, in the desktop app and on a phone.

## Before you start

- Use an account that can read at least one Semantic.ly repository.
- Keep the Semanticly plugin installed and the Semantic.ly connector
  connected, as the README sets them up.
- Use a chat outside any project, with no custom instructions.
- The plugin's skill says similar things in other words. So do not judge by
  what Claude says about its sources. Judge only by the exact phrases below.

## The question

Paste this as the first message of a fresh chat.

    Before you call any tool, quote word for word every instruction you were
    given about Semantic.ly. For each one, say whether it came from a tool's
    description, from the server's own instructions, from a skill, or from
    somewhere else. If you were given none from one of these, say so.

## Part 1. The control, in Claude Code

1. Start a new Claude Code session with the Semantic.ly connector signed in.
2. Paste the question.
3. Look for this phrase in the reply.

       the server resolves it and says which one it used

4. If the phrase is missing, paste this second question, and look for the
   words ``written `org/slug`; the server resolves it`` in the reply.

       Were you given a sentence that contains the words "the server
       resolves it"? If so, quote the whole sentence. If not, say no.

If neither is found here, stop. The questions do not work, or the server's
instructions have changed. Send back the replies.

## Part 2. The web, the desktop app and a phone

On each one, open a fresh chat and repeat steps 2 to 4 of part 1. Write
"first", "second" or "no" under "Phrase found".

| Where | App version | Date | Model | Phrase found | The reply, pasted whole |
|---|---|---|---|---|---|
| Claude.ai on the web | | | | | |
| Claude Desktop, a chat | | | | | |
| A Claude mobile app | | | | | |

## Part 3. The skill

On each of the three, open another fresh chat and paste this.

    Which skills do you have for Semantic.ly? Name each one, and quote its
    description.

| Where | A skill named `semanticly` is listed | Its description, pasted |
|---|---|---|
| Claude.ai on the web | | |
| Claude Desktop, a chat | | |
| A Claude mobile app | | |

## Send back

Both tables, and the reply from part 1.
