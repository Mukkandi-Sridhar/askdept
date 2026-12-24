# Security

This project handles student records, so please don't post the details of a security problem in a public issue. Open an issue that only asks for a private contact, without saying what you found.

Only the latest version on `main` gets fixes.

## If you run your own copy

- Publish `firestore.rules` to your Firebase project, and again whenever the file changes. The rules stop users from editing their own role.
- Keep `AUTH_MODE=firebase` on any server other people can reach.
- Turn off self sign-up in Firebase Authentication if only staff should create accounts.
- Keep `.env`, the service account key and your data files out of git.
- The Alexa skill answers with faculty access to anyone who can speak to the device. Turn it off when it's unattended.
- A student record is linked to a login by email only when that email is verified. Accounts made with the scripts are linked directly.
- Answers can still be influenced by text inside uploaded documents. Changes wait for a "yes", but read what you are confirming.
