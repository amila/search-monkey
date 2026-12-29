"""The services that documents can come from, such as SharePoint, Slack or an SFTP server, and what each needs to know.

Unstructured Ingest does the work, in the connectors' container; see layer.py. library.json says which services it has and what
each of them can be told, and is made from it; see library.py. SERVICES says it again for people: few questions, in plain words.
It holds no code for any one service. One that is not in it works all the same, and then asks in the library's own words.

The control plane checks with this file what it is given, and the container turns that into what the library wants.
"""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

LIBRARY: dict[str, dict] = json.loads(Path(__file__).with_name("library.json").read_text(encoding="utf-8"))
MANY = 10_000  # where the library would stop at 100 pages or messages unless it is told otherwise
FOLDER = {"name": "folder", "label": "Folder", "hint": "Leave it empty for everything there."}


def _ask(name: str, label: str, hint: str = "", **more) -> dict:
    """secret: is kept in the password store and never shown. long: a whole file is pasted. to: the password is sent there, so if
    it changes, the password has to be entered again. own: may be a server in the company's own network. free: may stay empty."""
    return {"name": name, "label": label, "hint": hint, **more}


def _secret(name: str, label: str, hint: str = "", **more) -> dict:
    return _ask(name, label, hint, secret=True, **more)


def _step(title: str, text: str, *fields: str, link: tuple[str, str] | None = None, copy: str = "") -> dict:
    """One thing to do before a service can be read, as people see it. fields: what they enter there. link: what it is called, and where
    it leads. copy: what has to be typed elsewhere exactly like this."""
    return {"title": title, "text": text, "fields": list(fields), "link": link and {"title": link[0], "address": link[1]}, "copy": copy}


_TENANT = _ask("tenant", "Directory (tenant) ID", to=True)
_CLIENT = _ask("client_id", "Application (client) ID")
_CLIENT_SECRET = _secret("client_secret", "Client secret", "Its value, not its ID. Under Certificates & secrets.")
_ATLASSIAN_EMAIL = _ask("email", "Email of the account", "Only for sites that end in .atlassian.net.", free=True)
_ATLASSIAN_KEY = _secret("key", "API token", "For .atlassian.net: from id.atlassian.com. For a server of your own: a personal access token.")
_FOLDER = _ask(**FOLDER, free=True)


def _microsoft(right: str) -> list[dict]:
    """How a program is let in to Microsoft 365. right: the one thing that it may do."""
    return [
        _step("Introduce Search Monkey to Microsoft", "Go to App registrations and press New registration. Call it Search Monkey, keep the rest as it is, and press "
              "Register. The page that opens shows these two.", "client_id", "tenant", link=("Open Microsoft Entra", "https://entra.microsoft.com")),
        _step("Let it read, and nothing more", "Under API permissions, press Add a permission, then Microsoft Graph, then Application permissions. Find this one and add it. "
              "Then press Grant admin consent.", copy=right),
        _step("Give it a password", "Under Certificates & secrets, press New client secret. Copy what is under Value, not the Secret ID. It is shown only once, "
              "and it ends on the day you choose there.", "client_secret")]


def _google(api: str, *more: str) -> list[dict]:
    """How a program is let in to Google Cloud."""
    return [
        _step("Make an account for Search Monkey", f"{api}Under IAM & Admin, open Service Accounts and press Create service account. Call it search-monkey.",
              link=("Open Google Cloud", "https://console.cloud.google.com/iam-admin/serviceaccounts")),
        _step("Let it read", *more),
        _step("Give Search Monkey its key", "Open the account, then Keys, and press Add key, Create new key, JSON. A file is downloaded. Open it with a text editor, "
              "and paste all of it here.", "account")]


_ATLASSIAN = _step(
    "Let Search Monkey in", "If the address ends in .atlassian.net, sign in with an account that may read only what monkeys should know, press Create API token, and "
    "enter its email address too. On a server of your own, make a personal access token in your profile there, and leave the email empty.",
    "email", "key", link=("Open Atlassian's API tokens", "https://id.atlassian.com/manage-profile/security/api-tokens"))

# group: files, or pages for all that is written in the service itself. set: what the library is told, by the names it has. In a
# text, {name} is what was entered; if any of them is empty, it is not told. when: (question, pattern, set if it fits, set if not).
# steps: what people do to add it, in order. Each question is in one of them; those that may stay empty can be left out, and are then
# offered below the first. mark and tint: its letters and their ground. also: other words to find it by. usual: shown first.
# called: the question whose answer gives the store its name. environment: the same as set, for what is read from
# there. pick: takes an ID out of a link. inside: the question for a folder, if a flow can take a smaller one below it.
SERVICES: dict[str, dict] = {
    "sharepoint": {
        "title": "SharePoint", "group": "files", "about": "Files of a SharePoint site, with all folders in it.",
        "help": "An administrator of Microsoft 365 registers an app in Microsoft Entra, with the application permission Sites.Read.All.",
        "mark": "SP", "tint": "#03696c", "also": "microsoft office 365", "usual": True, "called": "site",
        "steps": [_step("Which site?", "Open the site in your browser and copy its address.", "site"), *_microsoft("Sites.Read.All")],
        "fields": [_ask("site", "Address of the site", example="https://company.sharepoint.com/sites/Finance"),
                   _ask("library", "Document library", "Leave it empty for the usual one, called Documents.", free=True), _FOLDER,
                   _TENANT, _CLIENT, _CLIENT_SECRET],
        "inside": "folder", "where": "{site}",
        "set": {"site": "{site}", "library": "{library}", "path": "{folder}", "tenant": "{tenant}", "client_id": "{client_id}",
                "client_cred": "{client_secret}", "recursive": True}},
    "onedrive": {
        "title": "OneDrive", "group": "files", "about": "Files in one person's OneDrive for work.",
        "help": "An administrator of Microsoft 365 registers an app in Microsoft Entra, with the application permission Files.Read.All.",
        "mark": "OD", "tint": "#0a5ca8", "also": "microsoft office 365", "usual": True,
        "steps": [_step("Whose OneDrive?", "The address that this person signs in with.", "user"), *_microsoft("Files.Read.All")],
        "fields": [_ask("user", "Whose OneDrive", example="ana@company.com"), _FOLDER, _TENANT, _CLIENT, _CLIENT_SECRET],
        "inside": "folder", "where": "{user}",
        "set": {"user_pname": "{user}", "path": "{folder}", "tenant": "{tenant}", "client_id": "{client_id}",
                "client_cred": "{client_secret}", "recursive": True}},
    "google_drive": {
        "title": "Google Drive", "group": "files", "about": "A folder or shared drive, also Google's own documents and slides.",
        "help": "Make a service account in Google Cloud, allow the Drive API, and share the folder with the account's email address.",
        "mark": "GD", "tint": "#1a6b3c", "also": "docs slides gsuite workspace", "usual": True,
        "steps": [_step("Which folder?", "Open the folder or shared drive in your browser and copy its address.", "drive"),
                  *_google("In Google Cloud, find the Google Drive API and press Enable. ",
                           "In Google Drive, share the folder with the email address of that account, as a Viewer. It sees nothing else.")],
        "fields": [_ask("drive", "Link to the folder or shared drive", example="https://drive.google.com/drive/folders/1AbC…",
                        pick=r"/(?:folders|drives|d)/([\w-]+)|[?&]id=([\w-]+)|^([\w-]{10,})$"),
                   _secret("account", "Key file of the service account", "Paste all of the JSON file.", long=True)],
        "where": "{drive}", "set": {"drive_id": "{drive}", "service_account_key": "{account}", "recursive": True}},
    "dropbox": {
        "title": "Dropbox", "group": "files", "about": "Files in a Dropbox.",
        "help": "Make an app on dropbox.com/developers with the permissions files.metadata.read and files.content.read.",
        "mark": "Db", "tint": "#0b50c4", "usual": True,
        "steps": [
            _step("Make an app for Search Monkey", "Press Create app, choose Scoped access and Full Dropbox, and call it Search Monkey. Its page shows these two.", "app_key", "app_secret",
                  link=("Open Dropbox's app console", "https://www.dropbox.com/developers/apps")),
            _step("Let it read, and nothing more", "Under Permissions, tick these two and press Submit.", copy="files.metadata.read, files.content.read"),
            _step("Connect your Dropbox to it", "This step needs someone who knows a terminal. Open dropbox.com/oauth2/authorize?token_access_type=offline&response_type=code&client_id= with the "
                  "app key at its end, and press Allow. Put the code that you get, the app key and the app secret into this command. It answers with a refresh_token.",
                  "refresh_token", copy="curl https://api.dropbox.com/oauth2/token -d grant_type=authorization_code -d code=CODE -u APP_KEY:APP_SECRET")],
        "fields": [_FOLDER, _ask("app_key", "App key"), _secret("app_secret", "App secret"),
                   _secret("refresh_token", "Refresh token", "The long-lasting one. An access token ends after a few hours.")],
        "inside": "folder", "where": "Dropbox",
        "set": {"remote_url": "dropbox://{folder?}", "app_key": "{app_key}", "app_secret": "{app_secret}", "refresh_token": "{refresh_token}",
                "recursive": True}},
    "box": {
        "title": "Box", "group": "files", "about": "Files in a Box account.",
        "help": "Make a custom app with server authentication (JWT) in Box, have an administrator approve it, and share the folder with it.",
        "mark": "Bx", "tint": "#0a5a9c",
        "steps": [
            _step("Make an app for Search Monkey", "Press New App, choose Server, then JWT, and call it Search Monkey. Under Configuration, press Generate a Public/Private Keypair. "
                  "A file is downloaded. Open it with a text editor, and paste all of it here.", "config", link=("Open Box's developer console", "https://app.box.com/developers/console")),
            _step("Have it approved", "Under Configuration, submit the app. An administrator of your Box then approves it."),
            _step("Share the folder with it", "The app has an email address of its own, as its Service Account. In Box, invite that address to the folder, as a Viewer.")],
        "fields": [_FOLDER, _secret("config", "Settings file of the app", "Paste all of the JSON file that Box gives you.", long=True)],
        "inside": "folder", "where": "Box", "set": {"remote_url": "box://{folder?}", "box_app_config": "{config}", "recursive": True}},
    "sftp": {
        "title": "SFTP server", "group": "files", "tried": True, "about": "Files on a server that you sign in to with a name and a password.",
        "help": "Whoever runs the server can give you these. A sign-in with a key file is not possible yet.",
        "mark": "SF", "tint": "#3d4f61", "also": "ftp server",
        "steps": [_step("Which server?", "Whoever runs it can give you all of this.", "host", "port"),
                  _step("Let Search Monkey in", "Best with an account that may only read. A sign-in with a key file is not possible yet.", "user", "password")],
        "fields": [_ask("host", "Server", example="files.company.com", to=True, own=True),
                   _ask("port", "Port", usual="22", number=True), _ask("user", "User name"), _secret("password", "Password"),
                   _ask("folder", "Folder", "From where you are after signing in. Leave it empty for everything there.", free=True)],
        "inside": "folder", "where": "{host}",
        "set": {"host": "{host}", "port": "{port}", "username": "{user}", "password": "{password}",
                "remote_url": "sftp://{host}:{port}/{folder?}", "recursive": True}},
    "s3": {
        "title": "S3 bucket to collect from", "group": "files", "tried": True, "about": "A bucket that connectors collect from.",
        "help": "Make a key that may only list and read this bucket.",
        "mark": "S3", "tint": "#8a4b08", "also": "amazon aws garage r2 b2 minio", "called": "bucket",
        "steps": [_step("Which bucket?", "Its name, as your storage shows it.", "bucket", "endpoint", "region"),
                  _step("Let Search Monkey in", "Make a key that may only list and read this bucket.", "key_id", "secret")],
        "fields": [_ask("bucket", "Bucket", pattern=r"[A-Za-z0-9][A-Za-z0-9._-]{1,62}"), _FOLDER,
                   _ask("endpoint", "Address of the storage", "Leave it empty for Amazon.", example="https://s3.company.com", free=True, to=True,
                        own=True, web=True),
                   _ask("region", "Region", "Only if the storage asks for one. For Garage it is usually garage.", free=True, pattern=r"[A-Za-z0-9-]{1,50}"),
                   _ask("key_id", "Access key ID"), _secret("secret", "Secret access key")],
        "inside": "folder", "where": "{bucket}",
        "set": {"remote_url": "s3://{bucket}/{folder?}", "endpoint_url": "{endpoint}", "key": "{key_id}", "secret": "{secret}", "recursive": True},
        "environment": {"AWS_DEFAULT_REGION": "{region}"}},  # the library has no setting for it
    "azure": {
        "title": "Azure Blob Storage", "group": "files", "tried": True, "about": "Files in a container of a storage account.",
        "help": "In the Azure portal, open the storage account, then Access keys, and copy a connection string.",
        "mark": "Az", "tint": "#1b57a0", "also": "microsoft", "called": "container",
        "steps": [_step("Which container?", "Open your storage account in the Azure portal. It lists them under Containers.", "container",
                        link=("Open the Azure portal", "https://portal.azure.com")),
                  _step("Let Search Monkey in", "In the same storage account, under Security + networking, open Access keys. Press Show beside a connection string, and copy it.", "connection")],
        "fields": [_ask("container", "Container", pattern=r"[$a-z0-9][a-z0-9-]{1,62}"), _FOLDER,
                   _secret("connection", "Connection string", "It begins with DefaultEndpointsProtocol.")],
        "inside": "folder", "where": "{container}",
        "set": {"remote_url": "az://{container}/{folder?}", "connection_string": "{connection}", "recursive": True}},
    "gcs": {
        "title": "Google Cloud Storage", "group": "files", "about": "Files in a bucket.",
        "help": "Make a service account in Google Cloud with the role Storage Object Viewer, and a JSON key for it.",
        "mark": "GC", "tint": "#2f5fb3", "also": "google gcs bucket", "called": "bucket",
        "steps": [_step("Which bucket?", "Its name, as Google Cloud shows it under Buckets.", "bucket"),
                  *_google("", "Open the bucket, then Permissions, and press Grant access. Enter the email address of that account, with the role Storage Object Viewer.")],
        "fields": [_ask("bucket", "Bucket", pattern=r"[a-z0-9][a-z0-9._-]{1,221}"), _FOLDER,
                   _secret("account", "Key file of the service account", "Paste all of the JSON file.", long=True)],
        "inside": "folder", "where": "{bucket}",
        "set": {"remote_url": "gs://{bucket}/{folder?}", "service_account_key": "{account}", "recursive": True}},
    "github": {
        "title": "GitHub", "group": "files", "about": "Documents in a repository.",
        "help": "Make a fine-grained token on GitHub that may read the contents of this repository.",
        "mark": "GH", "tint": "#24292f", "also": "microsoft code repository", "called": "url",
        "steps": [_step("Which repository?", "Open it in your browser and copy its address.", "url"),
                  _step("Let Search Monkey in", "Under Repository access, choose Only select repositories and this one. Under Permissions, set Contents to Read-only. Then generate the token. If it "
                        "belongs to an organization, an administrator there may have to approve it.", "token",
                        link=("Make a token on GitHub", "https://github.com/settings/personal-access-tokens/new"))],
        "fields": [_ask("url", "Address of the repository", example="https://github.com/company/handbook", to=True, own=True, web=True),
                   _ask("branch", "Branch", "Leave it empty for the main one.", free=True), _secret("token", "Token")],
        "where": "{url}", "set": {"url": "{url}", "branch": "{branch}", "access_token": "{token}", "recursive": True}},
    "gitlab": {
        "title": "GitLab", "group": "files", "about": "Documents in a project.",
        "help": "Make a token on GitLab with the scope read_api.",
        "mark": "GL", "tint": "#a63d12", "also": "code repository", "called": "url",
        "steps": [_step("Which project?", "Open it in your browser and copy its address.", "url"),
                  _step("Let Search Monkey in", "In the project, open Settings, then Access tokens, and press Add new token. Choose the role Reporter and this scope. If your plan has no tokens for projects, "
                        "make a personal one in your own settings.", "token", copy="read_api")],
        "fields": [_ask("url", "Address of the project", example="https://gitlab.com/company/handbook", to=True, own=True, web=True),
                   _ask("branch", "Branch", "Leave it empty for the main one.", free=True), _secret("token", "Token")],
        "where": "{url}", "set": {"url": "{url}", "git_branch": "{branch}", "access_token": "{token}", "recursive": True}},
    "databricks_volumes": {
        "title": "Databricks volume", "group": "files", "about": "Files in a volume of Unity Catalog.",
        "help": "Make a token for a service principal that may read the volume.",
        "mark": "DB", "tint": "#a83222", "also": "unity catalog", "called": "volume",
        "steps": [_step("Which volume?", "Open it in Catalog Explorer. The three names are at its top, with dots between them.", "host", "catalog", "schema", "volume"),
                  _step("Let Search Monkey in", "Make a service principal that has these three on the volume and what holds it, and a token for it.", "token",
                        copy="USE CATALOG, USE SCHEMA, READ VOLUME")],
        "fields": [_ask("host", "Address of the workspace", example="https://company.cloud.databricks.com", to=True, web=True),
                   _ask("catalog", "Catalog"), _ask("schema", "Schema", usual="default"), _ask("volume", "Volume"), _FOLDER,
                   _secret("token", "Token")],
        "inside": "folder", "where": "{catalog}.{schema}.{volume}",
        "set": {"host": "{host}", "catalog": "{catalog}", "schema": "{schema}", "volume": "{volume}", "volume_path": "{folder}",
                "token": "{token}", "recursive": True}},
    "confluence": {
        "title": "Confluence", "group": "pages", "about": "Pages of your company's wiki.",
        "help": "Use an account that may read only what monkeys should know.",
        "mark": "Cf", "tint": "#1d4fa3", "also": "atlassian wiki", "usual": True,
        "steps": [_step("Which Confluence?", "Open it in your browser and copy the address, up to and with /wiki.", "url"), _ATLASSIAN],
        "fields": [_ask("url", "Address", example="https://company.atlassian.net/wiki", to=True, own=True, web=True),
                   _ask("spaces", "Spaces", "Their keys, such as HR, IT. Leave it empty for all.", free=True), _ATLASSIAN_EMAIL, _ATLASSIAN_KEY],
        "where": "{url}", "set": {"url": "{url}", "spaces": "{spaces}", "max_num_of_docs_from_each_space": MANY, "max_num_of_spaces": MANY},
        "when": ("url", r"^https://[^/]+\.atlassian\.net\b", {"cloud": True, "username": "{email}", "api_token": "{key}"}, {"token": "{key}"})},
    "notion": {
        "title": "Notion", "group": "pages", "about": "Pages and tables of a Notion workspace.",
        "help": "Make an integration on notion.so/my-integrations, and add it to the pages under Connections.",
        "mark": "No", "tint": "#2f2f2f", "also": "wiki", "usual": True,
        "steps": [
            _step("Make a connection for Search Monkey", "An owner of the workspace presses New connection, calls it Search Monkey, chooses API token and creates it. The token is under Configuration.", "key",
                  link=("Open Notion's connections", "https://app.notion.com/developers/connections")),
            _step("Choose what it may read", "On the same page, under Content access, press Edit access and tick the pages and tables. What is below a page comes too.")],
        "fields": [_ask("pages", "Links to the pages", "One on each line. What is below them comes too.", several=True, free=True,
                        pick=r"([0-9a-f]{32})(?:[?#].*)?$|([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"),
                   _ask("tables", "Links to the tables", "One on each line. Leave pages and tables empty for all that the integration may see.",
                        several=True, free=True, pick=r"([0-9a-f]{32})(?:[?#].*)?$|([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"),
                   _secret("key", "Secret of the integration")],
        "where": "Notion", "set": {"page_ids": "{pages}", "database_ids": "{tables}", "notion_api_key": "{key}", "recursive": True}},
    "jira": {
        "title": "Jira", "group": "pages", "about": "Issues, with their description and comments.",
        "help": "Use an account that may read only what monkeys should know.",
        "mark": "Ji", "tint": "#1f56b5", "also": "atlassian issues tickets",
        "steps": [_step("Which projects?", "The key of a project is at the beginning of its issues: HELP in HELP-12.", "url", "projects"), _ATLASSIAN],
        "fields": [_ask("url", "Address", example="https://company.atlassian.net", to=True, own=True, web=True),
                   _ask("projects", "Projects", "Their keys, such as HELP, OPS."), _ATLASSIAN_EMAIL, _ATLASSIAN_KEY],
        "where": "{projects} at {url}", "set": {"url": "{url}", "projects": "{projects}"},
        "when": ("url", r"^https://[^/]+\.atlassian\.net\b", {"cloud": True, "username": "{email}", "password": "{key}"}, {"token": "{key}"})},
    "zendesk": {
        "title": "Zendesk", "group": "pages", "about": "Articles of a help centre, or tickets.",
        "help": "In the Admin Center, under Apps and integrations, allow API tokens and make one.",
        "mark": "Zd", "tint": "#03363d", "also": "support tickets help centre", "called": "subdomain",
        "steps": [_step("Which Zendesk?", "Its name is the first part of the address that you open it with.", "subdomain", "items"),
                  _step("Let Search Monkey in", "This needs an API token that you have already. Zendesk gives out no new ones since October 27, 2026, and those from before end on April 30, 2027. "
                        "They are in the Admin Center, under Apps and integrations, API tokens.", "email", "token")],
        "fields": [_ask("subdomain", "Name of your Zendesk", "What comes before .zendesk.com.", to=True, pattern=r"[A-Za-z0-9-]{1,63}"),
                   _ask("items", "What to collect", choices={"articles": "Articles of the help centre", "tickets": "Tickets"}, usual="articles"),
                   _ask("email", "Email of the account"), _secret("token", "API token")],
        "where": "{subdomain}.zendesk.com",
        "set": {"subdomain": "{subdomain}", "item_type": "{items}", "email": "{email}", "api_token": "{token}"}},
    "slack": {
        "title": "Slack", "group": "pages", "about": "Messages of channels, with the answers to them, and files that were sent there.",
        "help": "Make an app on api.slack.com with channels:history, channels:read and files:read, install it, and invite it to the channels.",
        "mark": "Sl", "tint": "#4a154b", "also": "messages chat", "usual": True,
        "steps": [
            _step("Make an app for Search Monkey", "Press Create New App, call it Search Monkey, and choose your workspace. Then open OAuth & Permissions, and add these three under Bot Token Scopes.",
                  link=("Open Slack's apps", "https://api.slack.com/apps"), copy="channels:history, channels:read, files:read"),
            _step("Let it in", "At the top of the same page, press Install to Workspace and Allow. The token is then shown there.", "token"),
            _step("Which channels?", "In each channel, type /invite @Search Monkey. Then copy the link of the channel, and paste it here.", "channels")],
        "fields": [_ask("channels", "IDs of the channels", "At the end of a channel's link, such as C0123ABCD. One on each line.", several=True,
                        pick=r"/(?:archives|client/\w+)/([A-Z0-9]+)|^([A-Z0-9]{6,})$"),
                   _ask("since", "Only from this day on", example="2026-01-01", free=True, pattern=r"\d{4}-\d\d-\d\d"),
                   _secret("token", "Token of the bot", "It begins with xoxb-.")],
        "where": "{channels}", "set": {"channels": "{channels}", "start_date": "{since}", "token": "{token}"}},
    "discord": {
        "title": "Discord", "group": "pages", "about": "Messages of channels.",
        "help": "Make an app with a bot on discord.com/developers, allow it to read messages, and invite it to your server.",
        "mark": "Dc", "tint": "#4650b5", "also": "messages chat",
        "steps": [
            _step("Make a bot for Search Monkey", "Press New Application and call it Search Monkey. Under Bot, turn on Message Content Intent, press Reset Token, and copy the token.", "token",
                  link=("Open Discord's developer portal", "https://discord.com/developers/applications")),
            _step("Invite it to your server", "Under OAuth2, in the URL Generator, tick bot, then these two. Open the address that it makes, and choose your server.",
                  copy="View Channels, Read Message History"),
            _step("Which channels?", "Right-click a channel in Discord and choose Copy Link.", "channels")],
        "fields": [_ask("channels", "Links to the channels", "One on each line.", several=True, pick=r"/channels/\d+/(\d+)|^(\d{15,})$"),
                   _secret("token", "Token of the bot")],
        "where": "Discord", "set": {"channels": "{channels}", "token": "{token}", "limit": MANY}},
    "outlook": {
        "title": "Outlook email", "group": "pages", "about": "Emails in folders of one mailbox, such as a shared one. Attachments stay out.",
        "help": "An administrator of Microsoft 365 registers an app in Microsoft Entra, with the application permission Mail.Read.",
        "mark": "Ol", "tint": "#0b5a9e", "also": "microsoft office 365 mail",
        "steps": [_step("Which mailbox?", "A shared one, such as for support, is best.", "mailbox", "folders"), *_microsoft("Mail.Read")],
        "fields": [_ask("mailbox", "Mailbox", example="support@company.com"), _ask("folders", "Folders", "Such as Inbox. One on each line.",
                                                                                   several=True, usual="Inbox"),
                   _TENANT, _CLIENT, _CLIENT_SECRET],
        "where": "{mailbox}",
        "set": {"user_email": "{mailbox}", "outlook_folders": "{folders}", "tenant": "{tenant}", "client_id": "{client_id}",
                "client_cred": "{client_secret}", "recursive": True}},
    "salesforce": {
        "title": "Salesforce", "group": "pages", "about": "Accounts, cases, campaigns, leads or emails, each as a document.",
        "help": "Make a connected app with a certificate, and allow a user for it who may read only what monkeys should know.",
        "mark": "Sf", "tint": "#05628f", "also": "crm cases",
        "steps": [
            _step("What should it read?", "And as whom. Best is a user who may read only what monkeys should know.", "kinds", "user"),
            _step("Make a certificate", "This needs someone who knows a terminal. The command makes two files. Paste all of server.key here, and keep server.crt for the next step.", "private_key",
                  copy="openssl req -x509 -newkey rsa:2048 -nodes -keyout server.key -out server.crt -days 730 -subj /CN=search-monkey"),
            _step("Introduce Search Monkey to Salesforce", "In Setup, open App Manager and press New External Client App. Enable OAuth with the scopes api and refresh_token, enable the JWT Bearer Flow, and "
                  "upload server.crt. Under Policies, choose Admin approved users are pre-authorized, and allow the user from above. The consumer key is under Settings, OAuth Settings.", "consumer_key")],
        "fields": [_ask("kinds", "What to collect", "Any of Account, Case, Campaign, EmailMessage and Lead.", several=True, usual="Case",
                        pattern=r"Account|Case|Campaign|EmailMessage|Lead"),
                   _ask("user", "User name"), _secret("consumer_key", "Consumer key"),
                   _secret("private_key", "Private key", "Paste all of the file, which is often called server.key.", long=True)],
        "where": "{user}", "set": {"categories": "{kinds}", "username": "{user}", "consumer_key": "{consumer_key}", "private_key": "{private_key}"}},
    "airtable": {
        "title": "Airtable", "group": "pages", "about": "Tables, each as one document with all its rows.",
        "help": "Make a personal access token on airtable.com/create/tokens with data.records:read and schema.bases:read.",
        "mark": "At", "tint": "#7a4a00", "also": "tables",
        "steps": [_step("Let Search Monkey in", "Press Create token and call it Search Monkey. Add these two scopes, then the bases that monkeys should know.", "token",
                        link=("Make a token on Airtable", "https://airtable.com/create/tokens"), copy="data.records:read, schema.bases:read")],
        "fields": [_ask("bases", "Links to the bases", "One on each line. Leave it empty for all that the token may see.", several=True, free=True,
                        pick=r"(app\w{14}(?:/tbl\w{14})?)"),
                   _secret("token", "Personal access token")],
        "where": "Airtable", "set": {"list_of_paths": "{bases}", "personal_access_token": "{token}"}},
}


def kinds() -> list[str]:
    """In the order in which they are offered: those of files first."""
    return [*SERVICES, *sorted(set(LIBRARY) - set(SERVICES))]


def about(kind: str) -> dict:
    """One service, as SERVICES describes it, or as the library does if it is not there."""
    if kind in SERVICES:
        return SERVICES[kind]
    fields = [_ask(one["name"], one["name"].replace("_", " ").capitalize(), one["about"], secret=one["place"] == "access",
                   to=one["place"] == "connection", free=not one["needed"], several=one["type"] == "array", long=one["type"] == "object",
                   **({"number": True} if one["type"] == "integer" else {}))
              for one in LIBRARY[kind]["fields"] if one["type"] in ("string", "integer", "array", "object") and one["place"] != "download"]
    # What a form cannot leave to the person is told as the library has it, but for folders below, which are always wanted.
    more = {"recursive": True} if any(one["name"] == "recursive" for one in LIBRARY[kind]["fields"]) else {}
    return {"title": kind.replace("_", " ").capitalize(), "group": "pages", "about": "", "help": "", "fields": fields, "where": "",
            "set": {one["name"]: f"{{{one['name']}}}" for one in fields} | more}


def shown(kind: str) -> dict:
    """What the page needs to ask for it."""
    one = about(kind)
    steps = one.get("steps") or [_step("What it needs", "", *(field["name"] for field in one["fields"] if not field.get("free")))]
    return {"kind": kind, "title": one["title"], "group": one["group"], "about": one["about"], "help": one["help"], "steps": steps,
            "mark": one.get("mark", one["title"][:2]), "tint": one.get("tint", "#3d4f61"), "also": one.get("also", ""), "usual": bool(one.get("usual")),
            "called": one.get("called", ""),
            "tried": bool(one.get("tried")), "folders": bool(one.get("inside")), "own": any(field.get("own") for field in one["fields"]),
            "fields": [{key: value for key, value in field.items() if key not in ("pick", "pattern")} for field in one["fields"]]}


# --- checking


def check(kind, given: dict, near: bool = False, held: bool = False) -> tuple[dict, dict]:
    """What was entered, as it is kept: the settings, and what is secret. near: a server of the company's own may be meant.
    held: its secrets are kept already, so none need be there. Raises ValueError, in words for people."""
    if not isinstance(kind, str) or kind not in LIBRARY:
        raise ValueError("There is no such service")
    fields = {one["name"]: one for one in about(kind)["fields"]}
    if unknown := sorted(set(given) - set(fields)):
        raise ValueError(f"Unknown setting for {about(kind)['title']}: {', '.join(unknown)}")
    settings, secret = {}, {}
    for name, field in fields.items():
        value = _value(field, given.get(name, ""), near)
        if value == "" and field.get("usual"):
            value = field["usual"]
        if value == "" and not field.get("free") and not (held and field.get("secret")):
            raise ValueError(f"“{field['label']}” is missing")
        if not field.get("secret"):
            settings[name] = value
        elif value:
            secret[name] = value
    needs = {field["name"] for field in fields.values() if field.get("secret") and not field.get("free")}
    if secret and needs - set(secret):
        raise ValueError(f"Enter “{fields[min(needs - set(secret))]['label']}” too")  # they are kept together
    if kind in SERVICES and (rule := SERVICES[kind].get("when")) and re.search(rule[1], settings[rule[0]]):
        for text in rule[2].values():
            for name in _names(text):
                if name in settings and not settings[name]:
                    raise ValueError(f"“{fields[name]['label']}” is missing")
    return settings, secret


def _value(field: dict, value, near: bool) -> str:
    label, long = field["label"], field.get("long") or field.get("several")
    if isinstance(value, int) and field.get("number") and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or len(value) > (20_000 if field.get("long") else 4000):
        raise ValueError(f"“{label}” must be text, and not too long")
    value = value.strip()
    if not (value.replace("\r", "").replace("\n", "").replace("\t", "") if long else value).isprintable():
        raise ValueError(f"“{label}” has characters that cannot be right")
    if not value:
        return ""
    if field["name"] == "folder":
        return folder(value)
    if field.get("choices") and value not in field["choices"]:
        raise ValueError(f"“{label}” must be one of: {', '.join(field['choices'])}")
    if field.get("number") and not (value.isascii() and value.isdigit() and 0 < int(value) < 65_536):
        raise ValueError(f"“{label}” must be a number")
    if field.get("web"):
        value = _web(value, label, near)
    elif field.get("own") and not re.fullmatch(r"[A-Za-z0-9._-]{1,253}|[0-9a-fA-F:.]{2,45}", value):
        raise ValueError(f"“{label}” must be a name like files.company.com, with nothing before or after it")
    if field.get("several"):
        return "\n".join(dict.fromkeys(_one(field, one.strip()) for one in re.split(r"[\n,]", value) if one.strip()))
    return _one(field, value)


def _one(field: dict, value: str) -> str:
    if field.get("pick"):
        if not (found := re.search(field["pick"], value)):
            raise ValueError(f"“{field['label']}”: this is not a link or ID that fits: {value[:80]}")
        value = next(filter(None, found.groups()))
    if field.get("pattern") and not re.fullmatch(field["pattern"], value):
        raise ValueError(f"“{field['label']}” cannot be {value[:80]}")
    if "{" in value and not field.get("long") and not field.get("secret"):
        raise ValueError(f"“{field['label']}” cannot have a {{ in it")
    return value


def _web(value: str, label: str, near: bool) -> str:
    value = (value if "://" in value else f"https://{value}").rstrip("/")
    try:
        parts = urlsplit(value)
        good = parts.hostname and "@" not in parts.netloc and not parts.query and not parts.fragment and (parts.port or 1)
    except ValueError:
        good = False
    if not good or not value.isascii() or " " in value or parts.scheme not in ("http", "https"):
        raise ValueError(f"“{label}” must be like https://www.example.com")
    if parts.scheme == "http" and not near:
        raise ValueError(f"“{label}” must begin with https, or others on the way could read the password")
    return value


def folder(given) -> str:
    """A folder in a service, without a slash around it. Raises ValueError."""
    if not isinstance(given, str) or len(given) > 1000 or not given.isprintable():
        raise ValueError("The folder must be text")
    parts = given.strip().replace("\\", "/").strip("/").split("/")
    if parts == [""]:
        return ""
    # These mean something else to the library, or lead out of the folder that was allowed.
    if any(one.strip() in ("", ".", "..") for one in parts) or re.search(r"[*?\[\]{}#]", given):
        raise ValueError("Enter a folder such as Reports/2026, without * ? # or brackets")
    return "/".join(one.strip() for one in parts)


def goes_to(kind: str, settings: dict) -> dict:
    """Where the password is sent. If that changes, it must be entered again."""
    return {one["name"]: settings.get(one["name"], "") for one in about(kind)["fields"] if one.get("to") and not one.get("secret")}


def hosts(kind: str, settings: dict) -> list[str]:
    """The servers that can be the company's own, by name."""
    found = [settings.get(one["name"], "") for one in about(kind)["fields"] if one.get("own")]
    return [host for value in found if value and (host := (urlsplit(value).hostname if "://" in value else value))]


def where(kind: str, settings: dict) -> str:
    """For people."""
    one = about(kind)
    text = _fill(one["where"], settings) or one["title"]
    text = ", ".join(text.split("\n")).removeprefix("https://")
    return (f"{text}/{settings['folder']}" if settings.get("folder") else text)[:200]


# --- for the library


def _names(text) -> list[str]:
    return re.findall(r"\{(\w+)\??\}", text) if isinstance(text, str) else []


def _fill(text: str, given: dict) -> str:
    """Empty if what it needs is. {name?} may be empty."""
    if any(not given.get(name) for name in re.findall(r"\{(\w+)\}", text)):
        return ""
    return re.sub(r"\{(\w+)\??\}", lambda found: str(given.get(found[1], "")), text)


def environment(kind: str, given: dict) -> dict[str, str]:
    return {name: _fill(text, given) for name, text in about(kind).get("environment", {}).items()}


def for_library(kind: str, given: dict, below: str = "") -> dict[str, dict]:
    """What the library is told, by the part of it that wants to know: access, connection, index and download. below: a folder in
    the one that was set."""
    one = about(kind)
    if below and one.get("inside"):
        given = given | {"folder": "/".join(filter(None, (given.get("folder"), below)))}
    told = dict(one["set"])
    if rule := one.get("when"):
        told |= rule[2] if re.search(rule[1], given.get(rule[0], "")) else rule[3]
    found: dict[str, dict] = {"access": {}, "connection": {}, "index": {}, "download": {}}
    for name, value in told.items():
        if isinstance(value, str) and (value := _fill(value, given)) == "":
            continue
        for field in LIBRARY[kind]["fields"]:
            if field["name"] == name:
                shaped = value
                if field["type"] == "array":
                    shaped = [each for each in re.split(r"[\n,]\s*", value) if each]
                elif field["type"] == "integer":
                    shaped = int(value)
                elif name == "remote_url":
                    # With a slash at the end it is a folder for sure, also if it is called v1.2
                    shaped = value.rstrip("/") + "/" if not value.endswith("://") else value
                found[field["place"]][name] = shaped
    return found
