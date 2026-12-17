# Writing the docs

The help pages, the README and the commands' help text follow a house style
taken from ASD-STE100 Simplified Technical English, Issue 9: its writing rules,
not its dictionary. People read these pages, and since `/help.page` so do agents. Both
follow a short sentence with one instruction and one meaning per word more
reliably than a long one.

## The rules

1. **Short sentences.** A sentence in a procedure has 20 words at most (STE
   5.1). A descriptive sentence has 25 at most. A code span, or a command with
   its arguments, counts as one word.
2. **One instruction per sentence,** unless two actions happen at the same time
   (STE 5.2).
3. **Instructions are commands:** "Run `/cfg.icon`.", not "You can run
   `/cfg.icon`." or "`/cfg.icon` should be run." (STE 5.3).
4. **Active voice.** In a description, use the passive only when nobody knows
   who acts (STE 3.6).
5. **A condition comes first,** then a comma, then the command: "On Windows,
   close termapy before you upgrade." (STE 5.4).
6. **Lists for complex text.** The steps of a procedure are a numbered list. A
   sentence that lists three or more things becomes a bulleted list (STE 4.3).
7. **A note gives information, never an instruction** (STE 5.5).
8. **A warning starts with the command or the condition,** then says what goes
   wrong if the reader ignores it (STE 7.2, 7.3).
9. **One word, one meaning.** termapy's technical words are its commands, its
   config keys, the command verbs (clear, reset, delete, close, show, dump,
   list, info) and the words in `idioms.IDIOMS`. STE lets a product name its own
   technical nouns and verbs (STE 1.1, 1.8). Use such a word only in its
   meaning: "clear" empties, "delete" removes from disk. In prose, say
   "config", not "cfg"; `cfg` stays in code.

## What a rewrite keeps

- **Headings,** word for word: other pages and the code link to their anchors.
- **Code:** code blocks, code spans, commands, keys and file names.
- **Every fact.** A rewrite changes how a page says a thing, never what it
  says. A fact that turns out wrong is a separate fix.
- **Tables,** except a cell that breaks a rule above.

STE's dictionary is not used. It was built for aircraft maintenance and rules
out ordinary words that software documentation needs.

## Sources

The official text is free from the STE Maintenance Group
(<https://www.asd-ste100.org/>). It was not reachable when this page was
written, so the rule numbers above come from a summary of Issue 9, and the
25-word limit from a second source. Check the official text before citing a
rule number elsewhere.

- Rule summaries, Issue 9: <https://simplified-english.co.uk/rules-ste9.html>
- The 25-word limit for descriptive sentences:
  <https://techscribe.co.uk/techw/asd-simplified-technical-english.htm>
