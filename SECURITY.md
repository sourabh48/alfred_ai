# Security

ALFRED keeps bank records, documents and private history on your own PC. Reports of weak spots are welcome.

## Which version is supported

Security fixes go into the newest code on the `master` branch. The installers on the
[releases page](https://github.com/sourabh48/alfred_ai/releases) are older previews. They are not updated; a fix comes in a newer
release. Please check that the problem is still there in the newest code before you report it.

## How to report a problem

Please do not open a public issue, because that shows the weak spot to everyone.

1. Open the [private report form](https://github.com/sourabh48/alfred_ai/security/advisories/new), or choose **Security** and then
   **Report a vulnerability** on the repository page. You need a GitHub account.
2. Say what you found, the version or commit, and the steps to repeat it.
3. Say what someone could do with it.

Only you and the maintainers can read the report. If the form is not there, open a public issue that says only that you want to
report a security problem. Give no details in it.

## What to leave out

- Real bank, loan, tax, health or identity data, yours or anyone else's. Use made-up data.
- Passwords, keys, tokens, sign-in codes and backup passphrases.
- Databases, log files, backups and screenshots that show real records.

If a key was exposed, say which kind it was, never the key itself.

## What is in scope

- One person reading or changing another person's records, or getting past sign-in or phone pairing.
- Private data leaving the PC when ALFRED says it stays, for example through an AI service, a web search, a notification or a log.
- Text in a web page, document, email or message that makes ALFRED do something its owner did not ask for.
- A harmful file or address that reads other files, runs code or reaches the home network.
- An action that runs twice, or runs without the confirmation it should have.
- Weak spots in the backups, the installer or the saved keys.

## What is not in scope

- Attacks that need someone already signed in to Windows as the owner.
- Problems in outside services such as Google, GitHub or Ollama. Report those to them.
- The free service keys inside the installer. They can be taken out of it and can never be charged; this is known.
- Flooding a server with requests, or tricking people.

Test only on your own copy, with made-up data. Never test on another person's ALFRED.
