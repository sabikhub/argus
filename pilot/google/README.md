# Selected Sheets for the Argus pilot

Use a dedicated Google Cloud project owned by your company. Keep Google OAuth in
**External → Testing** for this pilot. The app requests only
`https://www.googleapis.com/auth/drive.file`. It can access selected files and files
previously granted to this app. The scope permits editing. Argus reads file metadata
and sharing permissions only. The older Drive Activity authorization tool must stay
disconnected from this deployment.

## One-time setup

1. Sign in to [Cloud Shell](https://shell.cloud.google.com/) as the company account.
   Review [setup-cloud.sh](setup-cloud.sh). Run the commands below. The script creates
   a dedicated project, enables APIs, restricts the Picker key to Argus, and configures
   a dedicated Pub/Sub channel. It never links a billing account. Check any Google
   billing prompts before proceeding. Running again reuses the project ID saved under
   `~/argus-pilot-cloud`. If Pub/Sub is unavailable, continue with the generated
   snapshot-only settings or run the script with `--snapshots-only`.

```bash
git clone --depth 1 --sparse https://github.com/sabikhub/argus.git argus-cloud
cd argus-cloud
git sparse-checkout set pilot/google
bash pilot/google/setup-cloud.sh
```

2. In the project shown by the script open **Google Auth Platform**. Configure
   Branding with the app name, support address and developer contact. Choose External,
   keep Testing and add the authorized Sheet owner as a test user. In Data Access add
   only the per-file scope above. Do not add Drive Activity or full Drive permissions.
3. Create a **Web application** OAuth client. Set the authorized JavaScript origin to
   `https://argus.nexityservices.com` and use this exact redirect URL

   `https://argus.nexityservices.com/app/protection/google/callback`

4. Download the web client JSON and the Cloud Shell file
   `~/argus-pilot-cloud/picker.env` to a private directory outside the repository.
   Never paste their contents in a chat, ticket or Git. The operator needs the two local
   file paths to activate the integration. The server reads the seven ARGUS_GOOGLE
   settings from its private environment. The two client settings come from the web
   client JSON. Recreate web and permissions after configuration.

## Verify with one authorized Sheet

Create a protection check, save the PC code privately and choose **Connect Google
and select a Sheet**. Approve access with the owner account and select one authorized
Sheet with no sensitive test content. The selection also adds that ID to the active
browser policy. Start the extension afterwards. Confirm the initial roles under
**Google permissions**. Confirm the active check says **Events subscribed + snapshots**
before testing quick changes. Subscribed means Google accepted the subscription.
It takes a real event to verify delivery.

With owner approval, share with an authorized test recipient outside the Argus
allowlist. Wait for the event, then remove access within ten minutes. Refresh
Protection. Check for the unlisted address, a removal record and quick-removal
review. Google may withhold details, particularly if the grant is removed before
permissions can be read. Record delivery failures separately from successful
snapshot comparisons. Google records do not identify a Windows PC.

Snapshots run roughly once a minute. A share removed between snapshots can be
missed without events. Check now requests an immediate comparison. A reported
error preserves the previous successful snapshot. Stop Google checks to disconnect
one file. Revoke the code to end the whole check. A Google subscription expires
by the end of the selected window. Argus ignores later events. Encrypted tokens
expire in the server cache by session end. Reports are retained for review. Use
the Google Account permissions page to withdraw the app grant completely.

See [Drive scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth),
[Workspace event scopes](https://developers.google.com/workspace/events/guides/auth)
and [Pub/Sub authentication](https://cloud.google.com/pubsub/docs/authenticate-push-subscriptions).
