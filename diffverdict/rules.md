# DiffVerdict rules

What every rule looks for, why it matters and how to fix it. `diffverdict explain RULE` prints an entry in the
terminal, and `diffverdict rules` lists them all, including the language packs. A pack rule without an entry
here is described in its own code (`diffverdict/langs/`). `rulebook.py` reads this file: keep one `###` heading per rule and one
`- Field: text` per line. `Bad` and `Good` may repeat; each one is a line of code.

Set a rule's behaviour in `diffverdict.toml`: `[rules]` takes `off`, `monitor`, `comment`, `block` or a severity,
and `[[suppress]]` waives a rule for some paths.

## Security

### SEC-SECRET-AWS
- Title: AWS access key id committed
- Severity: critical, blocks
- Matches: an AWS access key id (AKIA or ASIA and 16 more characters) on an added line, in any file.
- Why: anyone who can read the repository can use the key, and deleting the line does not remove it from history.
- Fix: Revoke the key and load it from a secret manager.
- Bad: aws_key = "AKIA<16 characters>"
- Good: aws_key = os.environ["AWS_ACCESS_KEY_ID"]
- Tune: a published sample key goes in `[pillars.security] allow_secrets`.
- Who: human

### SEC-SECRET-PRIVKEY
- Title: Private key material committed
- Severity: critical, blocks; high in tests and in Markdown pages
- Matches: the BEGIN line of a PEM private key (RSA, EC, OpenSSH, PGP and others), unless nothing follows it.
- Why: whoever reads the repository can act as the owner of the key, and it stays in history after removal.
- Fix: Remove the key from history and rotate it.
- Bad: a server.key file added next to the code
- Good: the key kept in a secret store and mounted at runtime
- Who: human

### SEC-SECRET-TOKEN
- Title: Provider API token committed
- Severity: critical, blocks
- Matches: tokens with a known format: GitHub, GitLab, Slack, Stripe, OpenAI-style and Google keys. High without a block in test code.
- Why: scanners find such tokens in public code within minutes, and history keeps them after removal.
- Fix: Rotate the token; inject it from the environment or a secret store.
- Bad: client = Client("ghp_<36 characters>")
- Good: client = Client(os.environ["GITHUB_TOKEN"])
- Tune: a published sample token goes in `[pillars.security] allow_secrets`.
- Who: human

### SEC-SECRET-URL
- Title: Credentials embedded in a connection URL
- Severity: critical, blocks; medium when the password repeats the user name on localhost or a compose service
- Matches: a URL with a user name and a password in it, unless the password is a placeholder.
- Why: connection strings get copied into logs, tickets and history, and the password goes with them.
- Fix: Move the password to a secret store and build the URL at runtime.
- Bad: DATABASE_URL = "postgres://app:<the password>@db/prod"
- Good: DATABASE_URL = os.environ["DATABASE_URL"]
- Who: human

### SEC-SECRET-WEBHOOK
- Title: Incoming-webhook URL committed
- Severity: critical, blocks
- Matches: Slack, Discord, Teams and Google Chat webhook URLs.
- Why: the URL is the credential. Anyone who has it can post as your integration.
- Fix: Rotate the webhook and load it from the environment.
- Bad: post("https://hooks.slack.com/services/<the full path>", text)
- Good: post(os.environ["SLACK_WEBHOOK_URL"], text)
- Who: human

### SEC-SECRET-GENERIC
- Title: Hard-coded credential-like value
- Severity: medium to critical; blocks when the value looks random
- Matches: a quoted value given to a name such as password, secret, token or api_key. Placeholders, references (`token_id`) and values that repeat the name are skipped.
- Why: a credential in code reaches everyone with the code and cannot be rotated without a release.
- Fix: Read credentials from configuration or a secret manager.
- Bad: db_password = "<a real password>"
- Good: db_password = settings.DB_PASSWORD
- Tune: random-looking values block; short or demo-like ones are medium. Test code is relaxed.
- Who: human

### SEC-SECRET-ASSIGN
- Title: Unquoted secret assigned in a config or env file
- Severity: medium to critical; blocks when the value looks random
- Matches: lines such as API_KEY=value in env, YAML, shell and other config files.
- Why: config files are committed by habit, and the secret then lives in every clone.
- Fix: Keep secrets out of the repository; commit an example file with placeholders.
- Bad: STRIPE_API_KEY=<the live key>
- Good: STRIPE_API_KEY=
- Who: human

### SEC-SECRET-IN-LOG
- Title: Sensitive value written to logs
- Severity: high
- Matches: a log or print call whose arguments (not the message text) name a password, token, secret or card number.
- Why: logs are kept for long, copied widely and read by more people than the secret was meant for.
- Fix: Never log credentials; log an identifier instead.
- Bad: logger.info("login %s %s", user, password)
- Good: logger.info("login %s", user.id)

### SEC-ENV-FILE
- Title: Environment file committed
- Severity: high; critical and blocking when it holds secrets
- Matches: a .env file in the diff. Names ending in .example, .sample, .template or .dist are fine.
- Why: .env files exist to hold secrets, so sooner or later this one will.
- Fix: Add it to .gitignore; commit a .env.example instead.
- Bad: git add .env
- Good: git add .env.example
- Who: human

### SEC-CRYPTO-HARDCODED-KEY
- Title: Hard-coded encryption or signing key
- Severity: critical, blocks
- Matches: a literal key given to a cipher, to jwt.sign or to a name such as signing_key.
- Why: everyone with the code can decrypt the data or forge signed tokens.
- Fix: Load keys from a KMS or secret store.
- Bad: jwt.sign(payload, "<a literal key>")
- Good: jwt.sign(payload, process.env.JWT_KEY)
- Who: human

### SEC-SQLI
- Title: SQL built from strings
- Severity: critical and blocking; high when only a table, column or index name is spliced in; low in tests
- Matches: SQL text or a database call whose string is put together with formatting, interpolation or concatenation. Constants and integer casts are fine.
- Why: a value that contains SQL changes the query: attackers read, change or delete data.
- Fix: Use parameterised queries / bound parameters.
- Bad: cur.execute(f"SELECT * FROM users WHERE name = '{name}'")
- Good: cur.execute("SELECT * FROM users WHERE name = %s", (name,))

### SEC-CMDI
- Title: Shell command execution
- Severity: high; critical when arguments are interpolated; blocks when user input reaches it
- Matches: calls that start a shell: subprocess with shell=True, os.system, execSync, Runtime.exec and others.
- Why: a value with a semicolon or a backtick in it runs a second command.
- Fix: Pass an argument vector to the process API; never build a shell string.
- Bad: subprocess.run(f"convert {name} out.png", shell=True)
- Good: subprocess.run(["convert", name, "out.png"])

### SEC-EVAL
- Title: Dynamic code evaluation
- Severity: high; critical and blocking when user input reaches it
- Matches: eval, exec and new Function in Python, JavaScript and TypeScript.
- Why: whoever controls the string runs code with your program's rights.
- Fix: Avoid eval/exec; use a parser or explicit dispatch.
- Bad: value = eval(text)
- Good: value = ast.literal_eval(text)

### SEC-DESER
- Title: Unsafe deserialization
- Severity: high; critical and blocking when user input reaches it
- Matches: loaders that can build arbitrary objects: pickle, yaml.load, Java ObjectInputStream, PHP unserialize, Ruby Marshal, .NET BinaryFormatter.
- Why: a crafted payload runs code while it is being loaded.
- Fix: Load untrusted data with a format that only holds data, such as JSON or yaml.safe_load.
- Bad: data = yaml.load(body)
- Good: data = yaml.safe_load(body)

### SEC-XSS
- Title: Raw HTML written to the page
- Severity: high; critical and blocking when user input can be followed into the value or is read just above it; low when every value is escaped; medium in minified and installed files
- Matches: innerHTML, outerHTML, dangerouslySetInnerHTML, document.write and insertAdjacentHTML with a value that is not a fixed string.
- Why: markup inside the value runs as script in the reader's session.
- Fix: Use textContent or a sanitiser such as DOMPurify.
- Bad: box.innerHTML = comment.body
- Good: box.textContent = comment.body

### SEC-SSRF
- Title: Outbound request to a variable URL
- Severity: medium; critical and blocking when user input reaches it
- Matches: HTTP client calls whose URL is a variable called url or target, or comes from the request.
- Why: a caller can make your server fetch internal addresses, including cloud metadata with credentials.
- Fix: Validate the host against an allow-list and block private/metadata ranges.
- Bad: requests.get(url)
- Good: requests.get(allowed_url(url))

### SEC-CSRF-OFF
- Title: CSRF protection disabled
- Severity: high; critical and blocking on an auth or payment endpoint
- Matches: csrf_exempt, csrf().disable(), WTF_CSRF_ENABLED = False and similar switches.
- Why: another site can then send requests with your user's session.
- Fix: Keep CSRF on for cookie-authenticated endpoints; use token auth for APIs.
- Bad: @csrf_exempt above def transfer(request)
- Good: def transfer(request), with the csrf token in the form

### SEC-PATH-TRAVERSAL
- Title: File path built from user input
- Severity: critical, blocks
- Matches: a file API that receives request data with no confinement check nearby. Command-line arguments don't count.
- Why: a path such as ../../etc/passwd reads or overwrites files outside the folder you meant.
- Fix: Resolve the path and check it stays inside the allowed directory (realpath + prefix check).
- Bad: open("uploads/" + request.args["f"])
- Good: open(safe_join("uploads", request.args["f"]))

### SEC-FILE-INCLUSION
- Title: PHP file included from request data
- Severity: critical, blocks
- Matches: include or require of a $_GET, $_POST, $_REQUEST or $_COOKIE value.
- Why: the caller chooses which file runs as code.
- Fix: Map request values to an allow-list of files.
- Bad: include $_GET["page"];
- Good: include $pages[$_GET["page"]] ?? "home.php";

### SEC-ZIP-SLIP
- Title: Archive extracted without path filtering
- Severity: medium
- Matches: tarfile or zipfile extractall without a filter argument.
- Why: an archive member named ../x is written outside the target folder.
- Fix: Use tarfile's filter='data' or validate member paths.
- Bad: tar.extractall(dest)
- Good: tar.extractall(dest, filter="data")

### SEC-XXE
- Title: XML parser resolves external entities
- Severity: high
- Matches: parser settings that load DTDs or entities, and Java XML factories created without hardening.
- Why: a crafted document reads local files or calls internal URLs.
- Fix: Disable DTDs and external entity resolution.
- Bad: XMLParser(resolve_entities=True)
- Good: XMLParser(resolve_entities=False, no_network=True)

### SEC-PROTO-POLLUTION
- Title: Deep merge of request data
- Severity: high
- Matches: lodash merge/set, jQuery deep extend or deepmerge fed with req.body, req.query or req.params.
- Why: a __proto__ key in the body changes every object in the process.
- Fix: Validate the shape first; reject __proto__/constructor keys.
- Bad: _.merge(options, req.body)
- Good: Object.assign(options, OptionsSchema.parse(req.body))

### SEC-MASS-ASSIGNMENT
- Title: Mass assignment from request data
- Severity: high
- Matches: a model created or updated straight from the request body.
- Why: a caller can set fields the form never showed, such as is_admin.
- Fix: Whitelist the fields that may be set.
- Bad: User.create(req.body)
- Good: User.create({ name: req.body.name, email: req.body.email })

### SEC-REDOS
- Title: Regular expression built from user input
- Severity: high
- Matches: a RegExp or re.compile call whose pattern comes from the request or a user value.
- Why: a crafted pattern can keep a CPU busy for minutes or match more than you meant.
- Fix: Escape the input (re.escape / lodash.escapeRegExp) or avoid dynamic regexes.
- Bad: re.search(request.args["q"], text)
- Good: re.search(re.escape(request.args["q"]), text)

### SEC-OPEN-REDIRECT
- Title: Redirect target taken from the request
- Severity: high
- Matches: a redirect to a request parameter such as next, url or return_to.
- Why: a link on your domain can send people to a phishing page.
- Fix: Only redirect to relative paths or an allow-listed host.
- Bad: return redirect(request.args["next"])
- Good: return redirect(local_path(request.args["next"]))

### SEC-SSTI
- Title: Template compiled from a string
- Severity: medium; critical and blocking when user input reaches it
- Matches: render_template_string, Handlebars.compile, new Template and similar calls.
- Why: a template that contains user text can run code on the server.
- Fix: Render fixed template files; pass user data only as context variables.
- Bad: render_template_string("Hi " + name)
- Good: render_template("hi.html", name=name)

### SEC-NOSQLI
- Title: NoSQL query built from raw request data
- Severity: high
- Matches: find, update or delete called with req.body or req.query itself, and the $where operator.
- Why: a body such as {"password": {"$ne": ""}} matches every user.
- Fix: Cast fields to expected types; never pass request objects as filters.
- Bad: users.findOne(req.body)
- Good: users.findOne({ email: String(req.body.email) })

### SEC-PUBLIC-EXPOSURE
- Title: Cloud resource made publicly accessible
- Severity: critical, blocks; medium for public IP switches; high in examples
- Matches: public bucket ACLs, disabled public access blocks, allUsers grants and publicly_accessible databases.
- Why: open buckets and databases are found by scanners within hours.
- Fix: Keep buckets private; share via signed URLs or a CDN with auth.
- Bad: acl = "public-read"
- Good: acl = "private"
- Who: human

### SEC-TLS-OFF
- Title: TLS certificate verification disabled
- Severity: critical, blocks
- Matches: verify=False, rejectUnauthorized: false, InsecureSkipVerify: true and the Java and Kotlin versions of the same.
- Why: anyone on the network path can read and change the traffic.
- Fix: Keep verification on; pin a CA bundle if needed.
- Bad: requests.get(url, verify=False)
- Good: requests.get(url, verify="/etc/ssl/internal-ca.pem")

### SEC-WEAK-PASSWORD-HASH
- Title: Fast hash used for password storage
- Severity: critical, blocks
- Matches: md5, sha1, sha256 or sha512 of a value named like a password.
- Why: a stolen table of fast hashes is cracked at billions of guesses a second.
- Fix: Use bcrypt, scrypt or argon2 with a per-user salt.
- Bad: digest = sha256(password)
- Good: digest = bcrypt.hashpw(password, bcrypt.gensalt())

### SEC-WEAK-HASH
- Title: Weak hash algorithm
- Severity: medium
- Matches: MD5 or SHA-1 from hashlib, Node's createHash or .NET.
- Why: two different inputs with the same MD5 or SHA-1 can be made on purpose, so it proves nothing.
- Fix: Use SHA-256+ (or a password KDF for passwords).
- Bad: hashlib.md5(data)
- Good: hashlib.sha256(data)
- Tune: for a cache key that needs no security, set "SEC-WEAK-HASH" = "low" or waive the path.

### SEC-RANDOM
- Title: Predictable random number used for a secret
- Severity: critical
- Matches: Math.random, random.choice, rand and similar given to a name such as token, nonce, salt or otp.
- Why: these generators can be predicted from a few outputs, so tokens can be guessed.
- Fix: Use a CSPRNG: `secrets` (Python), crypto.randomBytes (Node), crypto/rand (Go), SecureRandom (JVM), random_bytes (PHP), SecRandomCopyBytes (Swift).
- Bad: token = random.choice(ALPHABET)
- Good: token = secrets.token_urlsafe(32)

### SEC-JWT-NONE
- Title: JWT signature verification disabled
- Severity: critical, blocks; in a test's string it asks for a review
- Matches: the "none" algorithm, or verify_signature set to False.
- Why: anyone can write a token that says they are the administrator.
- Fix: Name the algorithm you sign with and keep signature verification on.
- Bad: jwt.decode(token, options={"verify_signature": False})
- Good: jwt.decode(token, key, algorithms=["RS256"])

### SEC-JWT-WEAK
- Title: JWT expiry or signature checks weakened
- Severity: high
- Matches: ignoreExpiration: true, verify_exp False or verify=False in a decode call.
- Why: a stolen token then works for ever.
- Fix: Keep exp and signature verification on.
- Bad: jwt.verify(token, key, { ignoreExpiration: true })
- Good: jwt.verify(token, key)

### SEC-DEBUG
- Title: Debug mode enabled
- Severity: medium; critical in production configuration
- Matches: DEBUG = True or app.run(debug=True).
- Why: debug pages show source, settings and sometimes a console to anyone who causes an error.
- Fix: Drive debug flags from the environment, default off.
- Bad: DEBUG = True
- Good: DEBUG = os.environ.get("DEBUG") == "1"

### SEC-ALLOWED-HOSTS-ANY
- Title: Host header validation disabled
- Severity: medium; high in production configuration
- Matches: ALLOWED_HOSTS = ["*"] in Django settings.
- Why: a forged Host header ends up in password reset links and caches.
- Fix: List the real hostnames.
- Bad: ALLOWED_HOSTS = ["*"]
- Good: ALLOWED_HOSTS = ["app.example.com"]

### SEC-CORS-ANY
- Title: CORS allows any origin
- Severity: medium; high in production configuration
- Matches: Access-Control-Allow-Origin: * and framework settings with the same effect.
- Why: any website can read the responses in your users' browsers.
- Fix: Restrict to an explicit allow-list of origins.
- Bad: allow_origins=["*"]
- Good: allow_origins=["https://app.example.com"]
- Tune: for a public, read-only API, waive the file with a reason.

### SEC-CORS-CREDS
- Title: CORS accepts any origin with credentials
- Severity: high
- Matches: a file that both allows every origin and allows credentials.
- Why: any site a logged-in user visits can read their data from your API.
- Fix: Use an explicit origin allow-list when credentials are on.
- Bad: cors({ origin: true, credentials: true })
- Good: cors({ origin: ["https://app.example.com"], credentials: true })

### SEC-OPEN-INGRESS
- Title: Network rule open to the whole internet
- Severity: high; critical and blocking for an administrative port
- Matches: 0.0.0.0/0 or ::/0 in an inbound rule. Default routes and outbound rules are skipped.
- Why: everything listening behind the rule is scanned and attacked within minutes.
- Fix: Restrict CIDR ranges to known networks.
- Bad: cidr_blocks = ["0.0.0.0/0"]
- Good: cidr_blocks = [var.office_cidr]
- Who: human

### SEC-CHMOD
- Title: World-writable permissions
- Severity: medium
- Matches: chmod 777 in scripts, or os.chmod with 0o777.
- Why: any user or process on the machine can replace the file.
- Fix: Grant the minimum permissions required.
- Bad: chmod 777 run.sh
- Good: chmod 755 run.sh

### SEC-CURL-BASH
- Title: Remote script piped into a shell
- Severity: high
- Matches: curl or wget output piped to sh, bash or zsh.
- Why: whatever the server sends today runs with your rights, and nobody saw it.
- Fix: Download, verify the checksum, then execute.
- Bad: curl https://example.com/install.sh | sh
- Good: curl -o install.sh URL && sha256sum -c install.sha256 && sh install.sh

### SEC-COOKIE-FLAGS
- Title: Session cookie without Secure or HttpOnly
- Severity: medium
- Matches: httpOnly: false, secure: false and the Django, Flask and Java versions of the same.
- Why: scripts or plain HTTP can then read the session cookie.
- Fix: Set Secure, HttpOnly and SameSite on session cookies.
- Bad: cookie: { httpOnly: false }
- Good: cookie: { httpOnly: true, secure: true, sameSite: "lax" }

### SEC-CRYPTO-ECB
- Title: Block cipher in ECB mode
- Severity: high
- Matches: AES/ECB, MODE_ECB, and Java's bare "AES", which defaults to ECB.
- Why: equal blocks encrypt to equal blocks, so the shape of the data shows through.
- Fix: Use an authenticated mode such as AES-GCM with a random nonce.
- Bad: Cipher.getInstance("AES")
- Good: Cipher.getInstance("AES/GCM/NoPadding")

### SEC-CRYPTO-WEAK-CIPHER
- Title: Broken or legacy cipher
- Severity: high
- Matches: DES, 3DES, RC4, RC2 and Blowfish.
- Why: these ciphers can be broken with modest resources.
- Fix: Use AES-GCM or ChaCha20-Poly1305.
- Bad: Cipher.getInstance("DES")
- Good: Cipher.getInstance("AES/GCM/NoPadding")

### SEC-CRYPTO-STATIC-IV
- Title: Constant IV or nonce
- Severity: high
- Matches: a literal, zero-filled or freshly allocated empty buffer used as an iv or nonce.
- Why: repeating a nonce reveals relations between messages, and with GCM it reveals the key material.
- Fix: Generate a fresh random IV/nonce per message.
- Bad: iv = bytes(16)
- Good: iv = os.urandom(12)

### SEC-PHP-SINK
- Title: Dangerous PHP construct
- Severity: critical, blocks
- Matches: extract() on request data, preg_replace with the /e modifier and assert() on a variable.
- Why: request data becomes variables or code.
- Fix: Remove extract()/the /e modifier/assert() on input.
- Bad: extract($_POST);
- Good: $name = $_POST["name"] ?? "";

### SEC-PHP-LOOSE-COMPARE
- Title: Loose comparison of hashes
- Severity: medium
- Matches: == next to md5, sha1, hash or hash_hmac in PHP.
- Why: two hashes that both look like 0e123 compare as equal.
- Fix: Use hash_equals().
- Bad: if (md5($p) == $stored)
- Good: if (hash_equals($stored, $computed))

### SEC-ANDROID-CLEARTEXT
- Title: Cleartext HTTP traffic allowed
- Severity: high
- Matches: usesCleartextTraffic or cleartextTrafficPermitted set to true.
- Why: anyone on the same network can read and change what the app sends.
- Fix: Use HTTPS; scope any exception to debug builds.
- Bad: android:usesCleartextTraffic="true"
- Good: a network-security-config that allows cleartext in debug builds only

### SEC-ANDROID-DEBUGGABLE
- Title: App marked debuggable
- Severity: high
- Matches: android:debuggable="true" in a manifest.
- Why: anyone with the device can attach a debugger and read the app's data.
- Fix: Let the build type set debuggable; never in release manifests.
- Bad: android:debuggable="true"
- Good: no debuggable attribute in the manifest

### SEC-ANDROID-USER-CERTS
- Title: User-installed certificates trusted
- Severity: medium
- Matches: certificates src="user" in a network security config.
- Why: a certificate someone was tricked into installing can intercept the app's traffic.
- Fix: Trust user CAs only in debug-overrides.
- Bad: <certificates src="user"/>
- Good: <debug-overrides> around the user certificates

### SEC-ANDROID-BACKUP
- Title: App data included in device backups
- Severity: low
- Matches: android:allowBackup="true".
- Why: tokens and private data are copied out of the app's sandbox.
- Fix: Set allowBackup=false or define backup rules.
- Bad: android:allowBackup="true"
- Good: android:allowBackup="false"

### SEC-ANDROID-EXPORTED
- Title: Exported component without a permission
- Severity: medium; high for providers and receivers
- Matches: an activity, service, receiver or provider with exported="true" and no permission. The launcher activity is skipped.
- Why: any other app on the device can call it.
- Fix: Set exported=false or require a signature permission.
- Bad: <provider android:exported="true">
- Good: <provider android:exported="false">

### SEC-WEBVIEW
- Title: WebView or storage exposed to other code
- Severity: high
- Matches: addJavascriptInterface, universal file access and world-readable storage modes.
- Why: a page shown in the WebView can call your code or read local files.
- Fix: Avoid JS bridges on untrusted content; keep file access and world modes off.
- Bad: webView.addJavascriptInterface(Bridge(), "app")
- Good: no bridge, or only on pages packaged with the app

### SEC-IOS-ATS
- Title: App Transport Security weakened
- Severity: high; medium for a scoped exception
- Matches: NSAllowsArbitraryLoads and its scoped variants set to true in a plist.
- Why: the app may then talk plain HTTP, which anyone on the network can read.
- Fix: Remove the exception and serve the host over HTTPS; if one host can't, scope the exception to that domain.
- Bad: NSAllowsArbitraryLoads = true
- Good: NSExceptionDomains with the one host that needs it

### SEC-IOS-INSECURE-STORAGE
- Title: Secret stored outside the Keychain
- Severity: high
- Matches: a token or password saved in UserDefaults, or kSecAttrAccessibleAlways.
- Why: UserDefaults is a plain file that ends up in backups.
- Fix: Store secrets in the Keychain with kSecAttrAccessibleWhenUnlockedThisDeviceOnly.
- Bad: UserDefaults.standard.set(token, forKey: "t")
- Good: keychain.set(token, accessible: .whenUnlockedThisDeviceOnly)

### SEC-DOCKER-ROOT
- Title: Container switched to run as root
- Severity: high
- Matches: USER root or USER 0 in a Dockerfile.
- Why: a break-out from a root process has far more rights on the host.
- Fix: Install as root in a build stage, then drop to a non-root USER.
- Bad: USER root
- Good: USER app

### SEC-DOCKER-UNPINNED
- Title: Base image not pinned
- Severity: medium
- Matches: a FROM line with no tag, or with :latest.
- Why: tomorrow's build can use a different image, with no diff to review.
- Fix: Pin to a version tag or @sha256 digest.
- Bad: FROM python:latest
- Good: FROM python:3.12.7-slim

### SEC-DOCKER-SOCKET
- Title: Docker socket mounted
- Severity: critical, blocks
- Matches: /var/run/docker.sock in YAML, JSON, Dockerfile, shell or Terraform.
- Why: a container that can talk to the Docker daemon is root on the host.
- Fix: Don't mount the Docker socket; use a rootless builder.
- Bad: - /var/run/docker.sock:/var/run/docker.sock
- Good: a rootless builder such as BuildKit or Kaniko

### SEC-PRIVILEGED
- Title: Privileged container
- Severity: critical
- Matches: privileged: true, --privileged, hostNetwork: true and hostPID: true.
- Why: the container shares the host's kernel rights, so it is no longer a boundary.
- Fix: Drop privileged mode; grant specific capabilities.
- Bad: privileged: true
- Good: capabilities: { add: ["NET_BIND_SERVICE"], drop: ["ALL"] }

### SEC-K8S-ESCALATION
- Title: Container can gain extra privileges
- Severity: high
- Matches: allowPrivilegeEscalation: true, runAsUser: 0 and broad added capabilities.
- Why: a bug in the app becomes control of the node.
- Fix: Set allowPrivilegeEscalation: false, runAsNonRoot: true and drop ALL capabilities.
- Bad: allowPrivilegeEscalation: true
- Good: allowPrivilegeEscalation: false

### SEC-K8S-RBAC-WILDCARD
- Title: Kubernetes role grants everything
- Severity: high
- Matches: a role with * for both verbs and resources.
- Why: any pod that uses the role controls the cluster.
- Fix: List only the verbs and resources the workload needs.
- Bad: verbs: ["*"] with resources: ["*"]
- Good: verbs: ["get", "list"] with resources: ["configmaps"]
- Who: human

### SEC-IAM-WILDCARD
- Title: IAM policy allows every action on every resource
- Severity: critical, blocks
- Matches: Action * together with Resource * in an Allow statement.
- Why: one leaked credential is then the whole account.
- Fix: Grant only the specific actions and resources needed.
- Bad: "Action": "*", "Resource": "*"
- Good: "Action": "s3:GetObject", "Resource": "arn:aws:s3:::reports/*"
- Who: human

### SEC-IAM-PUBLIC-PRINCIPAL
- Title: Resource policy open to any principal
- Severity: critical, blocks
- Matches: Principal * with no Condition in an Allow statement.
- Why: every AWS account, or everyone, can use the resource.
- Fix: Name the principals, or add a restrictive Condition.
- Bad: "Principal": "*"
- Good: "Principal": { "AWS": "arn:aws:iam::<account>:role/reader" }
- Who: human

### SEC-INFRA-WEAKENED
- Title: Infrastructure safeguard disabled
- Severity: medium; low in examples
- Matches: encryption, key rotation, deletion protection, logging or IMDSv2 switched off.
- Why: the mistake shows only on the day you need the backup, the log or the protection.
- Fix: Keep encryption, rotation, deletion protection and audit logging on.
- Bad: deletion_protection = false
- Good: deletion_protection = true

### SEC-GHA-SCRIPT-INJECTION
- Title: Untrusted event data in a workflow script
- Severity: high; critical and blocking in a privileged workflow
- Matches: an issue title, PR body, branch name or similar interpolated in a run or script block.
- Why: a PR title that contains shell syntax runs as a command in your job.
- Fix: Pass the value through `env:` and reference it as "$VAR" in the script.
- Bad: run: echo "${{ github.event.issue.title }}"
- Good: env: { TITLE: "${{ github.event.issue.title }}" }, then run: echo "$TITLE"

### SEC-GHA-UNPINNED
- Title: Third-party action not pinned to a commit
- Severity: medium; high in a job with secrets
- Matches: uses: owner/action@tag for owners other than actions and github.
- Why: whoever controls the tag can change what runs in your pipeline.
- Fix: Pin to the full commit SHA (`uses: owner/action@<40-char sha>  # v1.2.3`).
- Bad: uses: some/action@v1
- Good: uses: some/action@<40-character commit id>  # v1.2.3

### SEC-CI-PWN-REQUEST
- Title: Privileged workflow checks out untrusted code
- Severity: critical, blocks
- Matches: a pull_request_target workflow that checks out the PR's head.
- Why: anyone can open a PR whose code then runs with your secrets.
- Fix: Use `pull_request`, or never check out the PR head in a privileged job.
- Bad: on: pull_request_target with ref: github.event.pull_request.head.sha
- Good: on: pull_request

### SEC-CI-PERMS
- Title: Workflow token can write everything
- Severity: high
- Matches: permissions: write-all in a workflow.
- Why: one compromised step can push code, publish releases and change settings.
- Fix: List only the permissions the job needs, for example `contents: read`.
- Bad: permissions: write-all
- Good: permissions: { contents: read }

### SEC-DEP-INDEX
- Title: Package index changed
- Severity: medium; high for an extra index
- Matches: an added extra index URL, find-links, index-url or trusted-host.
- Why: with two indexes pip takes the highest version from either, so a stranger can publish your internal package name.
- Fix: Use one index that proxies PyPI (`--index-url`), or pin internal packages by hash.
- Bad: --extra-index-url https://pypi.internal/simple
- Good: --index-url https://pypi.internal/simple
- Who: human

### SEC-DEP-INSTALL-SCRIPT
- Title: npm install script added
- Severity: high
- Matches: a new preinstall, install, postinstall or prepare script in package.json.
- Why: it runs on every machine that installs the package, and is how most npm attacks execute.
- Fix: Prefer an explicit build step people run on purpose; if the hook is needed, say why in the PR.
- Bad: "postinstall": "node setup.js"
- Good: "setup": "node setup.js"
- Who: human

### SEC-DEP-SOURCE
- Title: Dependency installed from git or a URL
- Severity: medium
- Matches: a dependency whose version is a git repository or an archive URL.
- Why: there are no advisories for it and its content can change under the same name.
- Fix: Depend on a published release; if you must use git, pin a full commit SHA.
- Bad: "lib": "git+https://github.com/x/lib.git"
- Good: "lib": "^2.1.0"

### SEC-DEP-TYPOSQUAT
- Title: Dependency name is one typo from a popular one
- Severity: high, low confidence
- Matches: a new direct dependency whose name is one edit away from a well-known package.
- Why: lookalike packages steal credentials at install time.
- Fix: Check that the name is the package you meant before you install or merge.
- Bad: reqeusts==2.32.0
- Good: requests==2.32.0
- Who: human

### SEC-DEP-MALWARE
- Title: Known malicious package added
- Severity: critical, blocks
- Matches: with `--osv` or `osv = true`: an added version listed as malware on OSV.dev.
- Why: installing it once is enough; assume the machine's secrets are gone.
- Fix: Remove it, rotate every secret the build or a developer machine could reach, and find out how it was added.
- Bad: a version with a MAL- advisory
- Good: the genuine package at a clean version
- Who: human

### SEC-DEP-VULN
- Title: Dependency with known vulnerabilities added
- Severity: high
- Matches: with `--osv` or `osv = true`: an added version with an advisory on OSV.dev.
- Why: the flaw is public, so it will be tried.
- Fix: Move to a fixed version (see the advisory), or record in the PR why the vulnerable code isn't reachable.
- Bad: the version named in the advisory
- Good: the first fixed version

### SEC-DEP-OSV-UNAVAILABLE
- Title: Dependency advisories were not checked
- Severity: info
- Matches: `--osv` was on, but OSV.dev did not answer.
- Why: no findings here means not checked, not safe.
- Fix: Re-run when api.osv.dev is reachable, or set DIFFVERDICT_OSV_URL to a mirror.
- Bad: a build machine with no network access to api.osv.dev
- Good: DIFFVERDICT_OSV_URL set to a mirror the machine can reach
- Who: human

## Risk

### RISK-SIZE
- Title: Large change
- Severity: low above 200 lines, medium above 400, high above 1000
- Matches: changed lines, not counting generated files and moved code. Tests count half.
- Why: reviewers find fewer defects per line as a change grows; past about 400 lines they skim.
- Fix: Split the change into parts that can be reviewed on their own, ideally under 400 lines each.
- Bad: one PR with a refactor, a feature and a formatting sweep
- Good: three PRs, one for each
- Tune: `[pillars.risk] size_medium` and `size_high`.
- Who: human

### RISK-SPREAD
- Title: Change touches many files
- Severity: medium above 15 files, high above 40 production files
- Matches: the number of files. A sweep with a few lines per file is at most medium.
- Why: nobody keeps forty files in mind, so interactions between them go unseen.
- Fix: Split by component, or say in the description which files hold the real change.
- Bad: a rename across 60 files together with a behaviour change
- Good: the rename in its own PR
- Tune: `[pillars.risk] files_medium` and `files_high`.
- Who: human

### RISK-SCATTER
- Title: Change spread evenly over many directories
- Severity: medium
- Matches: at least 5 files in 3 directories and 150 lines, with no file that holds most of the change.
- Why: scattered changes introduce more defects than concentrated ones of the same size.
- Fix: Split by component, or point reviewers at the core change.
- Bad: 30 lines in each of 8 unrelated modules
- Good: one PR per module, or one with a clear centre
- Who: human

### RISK-SENSITIVE
- Title: Sensitive area changed
- Severity: high
- Matches: production code under paths such as auth, login, payments, billing, crypto or secrets. Tests, docs and comment-only edits are skipped.
- Why: a small mistake here gives access or moves money, so a person should read it line by line.
- Fix: Require a code owner / security reviewer. Working alone, read the change again yourself before merging.
- Bad: merging an edit to app/auth/session.py unread
- Good: the same edit, read by someone who knows the login flow
- Tune: "RISK-SENSITIVE" = "medium" stops asking for a person on every such change.
- Who: human

### RISK-MIGRATION
- Title: Database migration included
- Severity: medium
- Matches: files under a migration folder.
- Why: a migration runs once on real data and often can't be undone.
- Fix: Confirm it is backward compatible and reversible.
- Bad: a new NOT NULL column with no default
- Good: a nullable column, a backfill, then the constraint
- Who: human

### RISK-DESTRUCTIVE-MIGRATION
- Title: Migration that deletes data
- Severity: high
- Matches: DROP, TRUNCATE or remove_column in a migration, outside its downgrade step.
- Why: the data is gone as soon as it deploys, and code still running may need it.
- Fix: Use expand/contract: deprecate first, drop later.
- Bad: op.drop_column("users", "email") in the same release that stops using it
- Good: stop using the column now, drop it in a later release
- Who: human

### RISK-DB-REQUIRED-COLUMN
- Title: Required column added without a default
- Severity: high
- Matches: ADD COLUMN ... NOT NULL with no default, on a table the PR does not create (SQL, Alembic, Rails). MySQL syntax is skipped.
- Why: the existing rows would have no value, so the database refuses and the deploy stops. It works on an empty test database.
- Fix: Give it a default, or add it as nullable, fill the existing rows, then make it NOT NULL.
- Bad: ALTER TABLE orders ADD COLUMN region text NOT NULL;
- Good: ALTER TABLE orders ADD COLUMN region text NOT NULL DEFAULT 'eu';

### RISK-DB-RENAME
- Title: Column or table renamed in one step
- Severity: medium
- Matches: RENAME COLUMN, RENAME TO, rename_column, rename_table and Alembic's new_column_name on an existing table.
- Why: until every server runs the new code, the old code asks for a name that is gone.
- Fix: Add the new name, write to both, move the readers, and drop the old name in a later release.
- Bad: op.alter_column("orders", "total", new_column_name="amount")
- Good: add amount next to total, and remove total one release later
- Who: human

### RISK-DB-LOCK
- Title: Migration that blocks writes while it runs
- Severity: low
- Matches: PostgreSQL CREATE INDEX without CONCURRENTLY, a new constraint without NOT VALID, and SET NOT NULL, on an existing table.
- Why: every insert and update waits until it is done. That is nothing on a small table and an outage on a large one.
- Fix: Use CREATE INDEX CONCURRENTLY, or add the constraint as NOT VALID and VALIDATE it afterwards.
- Bad: CREATE INDEX orders_user_idx ON orders USING btree (user_id);
- Good: CREATE INDEX CONCURRENTLY orders_user_idx ON orders USING btree (user_id);
- Who: human

### RISK-SCHEMA-REBUILD
- Title: Database recreated at every start
- Severity: high; critical and blocks in a production profile or path
- Matches: a Hibernate, Spring or Quarkus schema setting of `create`, `create-drop` or `drop-and-create`. Test, dev and local profiles, in-memory databases and local compose files are left out.
- Why: the tables are dropped when the application starts, so the next deployment deletes the data.
- Fix: Use `validate` or `none` and change the schema with migrations (Flyway, Liquibase).
- Bad: spring.jpa.hibernate.ddl-auto=create-drop in application-prod.properties
- Good: spring.jpa.hibernate.ddl-auto=validate
- Who: human

### RISK-CI
- Title: CI/CD pipeline changed
- Severity: medium; low for a small edit
- Matches: workflow and pipeline files. An edit is small when it removes no check and touches no condition or permission.
- Why: the pipeline decides what gets checked and holds the deploy secrets.
- Fix: Check that no test, scan or approval step was dropped and that permissions did not grow.
- Bad: continue-on-error: true on the test step
- Good: the failing test fixed
- Who: human

### RISK-INFRA
- Title: Infrastructure definition changed
- Severity: medium; low for examples and version pins
- Matches: Terraform, Dockerfile, Kubernetes, Helm and compose files.
- Why: it changes running systems, and tests seldom cover it.
- Fix: Read the plan or a dry run (`terraform plan`, `kubectl diff`) before applying it.
- Bad: merging a Terraform change nobody planned
- Good: the plan output pasted in the PR
- Who: human

### RISK-DEPS
- Title: Dependency manifest changed
- Severity: low
- Matches: package.json, pyproject.toml, go.mod and similar files.
- Why: new packages bring their own code, licence and maintainers.
- Fix: Check licences and advisories for new packages.
- Bad: a package added for one helper function
- Good: a known package at a pinned version, with the reason in the PR
- Tune: `--osv` checks added versions against OSV.dev.
- Who: human

### RISK-GUARD-REMOVED
- Title: Validation or authorization guard removed
- Severity: high
- Matches: more removed than added lines that raise a validation or permission error, return 401 or 403, or require a login.
- Why: a missing check is the most common real vulnerability, and no test fails when it goes.
- Fix: Confirm the check moved elsewhere, or add a test proving it's unnecessary.
- Bad: deleting "raise PermissionDenied" to make a test pass
- Good: keeping the check and fixing the test's user
- Who: human

### RISK-CONTROL-REMOVED
- Title: Security control removed
- Severity: medium; high for two or more lines or in a sensitive area
- Matches: deleted lines about authorization, escaping, path confinement, limits or signatures with nothing similar added.
- Why: the code still works without the control, so only a reader can notice it is gone.
- Fix: Confirm the check moved elsewhere or is no longer needed; add a test.
- Bad: removing the escape() call around a value shown in HTML
- Good: moving the escaping into the template and testing it
- Who: human

### RISK-TF-ADDRESS
- Title: Terraform resource renamed without a moved block
- Severity: high; medium when the PR is marked as breaking
- Matches: a resource renamed in place, or count replaced by for_each, with no moved block.
- Why: Terraform destroys the old resource and creates a new one, data included.
- Fix: Add a `moved` block from the old address to the new one.
- Bad: resource "aws_db_instance" "db" renamed to "main"
- Good: moved { from = aws_db_instance.db  to = aws_db_instance.main }

### RISK-TF-INTERFACE
- Title: Terraform module input or output removed
- Severity: medium
- Matches: a variable or output that disappears from a module, unless the PR is marked as breaking.
- Why: every caller that uses it fails at the next plan.
- Fix: Keep it (deprecated) for a release, or mark the PR as a breaking change (`feat!:`).
- Bad: deleting output "vpc_id"
- Good: keeping the output and pointing it at the new value

### RISK-RELAND
- Title: Reverted change applied again
- Severity: medium
- Matches: a title that starts with reland, reapply or roll forward.
- Why: it broke something once, and the reason may still be there.
- Fix: Link the revert and describe what changed since.
- Bad: "Reapply cache change"
- Good: "Reapply cache change: the key now includes the tenant (see the revert)"

### RISK-DELETIONS
- Title: Many files deleted
- Severity: medium
- Matches: more than 5 deleted files.
- Why: something outside the diff may still use them.
- Fix: Search for remaining uses of what was deleted and say in the description why it can go.
- Bad: deleting a folder that a nightly job still reads
- Good: "Unused since the export moved; no references left"
- Who: human

### RISK-TOGETHER
- Title: One half of a pair changed
- Severity: low; high with `mode = "review"`
- Matches: a file named under `when` in a `[[together]]` entry changed and no file under `expect` is in the diff. White space and file modes don't count. With `mode = "comment"` (the default) it is advice only.
- Why: somebody wrote down that these files go stale when only one of them changes.
- Fix: Update the other half as well, or say in the PR why it stays as it is.
- Bad: api/orders.proto changed, docs/api/ untouched
- Good: both changed in one PR
- Tune: the `[[together]]` entries in `diffverdict.toml`.

### RISK-OUT-OF-SCOPE
- Title: Files outside the paths allowed for this task
- Severity: high
- Matches: changed files that match none of the paths given with `--allowed-paths` (or `allowed_paths` of the MCP tool). Renames count with both names. Without the option there is never a finding.
- Why: the person who gave the task said where the change belongs, and nobody expects edits elsewhere.
- Fix: Undo the edits outside those paths, or ask the person to allow them. Don't widen the limit yourself.
- Bad: a task for src/billing/ that also edits src/auth/login.py
- Good: only files under src/billing/ and tests/billing/ changed
- Tune: change the paths on the command line. The configuration can't turn it off.

### RISK-MIXED
- Title: Change spans many top-level areas
- Severity: low
- Matches: files in more than 4 top-level folders.
- Why: unrelated changes in one PR are harder to review and to revert.
- Fix: Put unrelated changes in separate PRs so each can be reviewed and reverted on its own.
- Bad: one PR for the API, the website, the docs and the build
- Good: one PR per purpose

### RISK-JAVA-MIGRATION-EDITED
- Title: Existing Flyway migration changed
- Severity: high
- Matches: a versioned Flyway script (`V3__add_index.sql`) that already existed and is edited, or renamed to another version or name.
- Why: a database that has already run it does not get the change, and Flyway refuses to start because the stored checksum or version no longer matches.
- Fix: Put the change in a new migration with the next version. Edit in place only if no shared database has run this one.
- Bad: an ALTER TABLE added to V3__create_orders.sql
- Good: the same ALTER TABLE in a new V4__add_order_status.sql

### RISK-JAVA-ROUTE-REMOVED
- Title: Spring route removed or renamed
- Severity: medium
- Matches: a `@GetMapping`, `@PostMapping`, `@RequestMapping` (and so on) path that was removed and appears nowhere in the new code of the PR. Feign and HTTP-interface clients are left out.
- Why: clients that still call the old path get a 404.
- Fix: Keep the old route for one release (a mapping takes several paths), or say in the PR that its clients have moved.
- Bad: @RequestMapping("/api/diary")  // was "/diary"
- Good: @RequestMapping({"/api/diary", "/diary"})

### RISK-PY-LIVE-MODEL
- Title: Django migration uses the current model class
- Severity: medium
- Matches: a numbered Django migration that imports a model from a `models` module and queries it.
- Why: the migration runs again on every new database, against a schema older than today's class. Once the model gains a column, the query asks for one that is not there yet.
- Fix: Get the model as it was at that point with `apps.get_model`.
- Bad: from shop.models import Order
- Good: Order = apps.get_model("shop", "Order")

### RISK-PY-NO-REVERSE
- Title: Django data migration without a reverse
- Severity: low
- Matches: `migrations.RunPython` with only the forward function.
- Why: `migrate <app> <previous>` stops with IrreversibleError, usually in the middle of a rollback.
- Fix: Pass a function that undoes it, or `migrations.RunPython.noop` when leaving the data as it is is fine.
- Bad: migrations.RunPython(fill_slugs)
- Good: migrations.RunPython(fill_slugs, migrations.RunPython.noop)

## Code quality

### QUAL-DEBUG
- Title: Debug statement left in code
- Severity: low
- Matches: print, console.log, debugger, breakpoint and fmt.Print in production code.
- Why: it clutters output and can show data that was not meant to be shown.
- Fix: Use the project logger or remove it.
- Bad: console.log("here", user)
- Good: logger.debug("loaded user", { id: user.id })
- Tune: for a command-line tool that prints on purpose, set "QUAL-DEBUG" = "off".

### QUAL-BROAD-EXCEPT
- Title: Overly broad exception handler
- Severity: medium
- Matches: bare except, except Exception and empty catch blocks.
- Why: it also catches typos and bugs, which then look like the error you expected.
- Fix: Catch the specific exceptions you can handle.
- Bad: except Exception:
- Good: except (KeyError, ValueError):

### QUAL-SWALLOW
- Title: Exception silently swallowed
- Severity: high
- Matches: a broad except followed by pass or continue.
- Why: the failure leaves no trace, and wrong data is found weeks later.
- Fix: Log or re-raise; silent failures are hard to debug.
- Bad: except Exception:
- Bad:     pass
- Good: except OSError as e:
- Good:     log.warning("cache not written: %s", e)

### QUAL-SUPPRESS
- Title: Linter or type-checker warning switched off
- Severity: low
- Matches: noqa, type: ignore, eslint-disable, @ts-ignore, @SuppressWarnings, nolint and similar comments.
- Why: the warning is often right, and nobody looks at the line again.
- Fix: Fix what the tool reports; if the warning is wrong, name the exact rule and add the reason.
- Bad: total = add(a, b)  # type: ignore
- Good: total = add(a, b)  # type: ignore[arg-type]  # stub is wrong, see the upstream issue

### QUAL-TODO
- Title: TODO or FIXME added
- Severity: low
- Matches: TODO, FIXME, HACK and XXX on an added line.
- Why: notes in code are rarely found again.
- Fix: Finish it now, or open an issue and link it from the comment.
- Bad: # TODO handle errors
- Good: # Errors are retried by the caller (issue 214 tracks a dead-letter queue)

### QUAL-COMMENTED-CODE
- Title: Commented-out code
- Severity: low
- Matches: a comment that reads like a statement.
- Why: readers can't tell whether it is a leftover or a plan, and it goes stale.
- Fix: Delete it; git keeps the old version.
- Bad: # result = old_parser(text)
- Good: result = parse(text)

### QUAL-TS-ANY
- Title: TypeScript `any` used
- Severity: low
- Matches: ": any" and "as any" in TypeScript.
- Why: the compiler stops checking everything the value touches.
- Fix: Use the real type, or `unknown` and narrow it before use.
- Bad: function save(data: any)
- Good: function save(data: Order)

### QUAL-LONG-LINES
- Title: Many long lines
- Severity: low
- Matches: more than 3 added lines over 120 characters in one file.
- Why: long lines hide their end in a side-by-side review.
- Fix: Break the long lines, or run the project's formatter.
- Bad: one call with nine arguments on a 180-character line
- Good: the same call with one argument per line
- Tune: `[pillars.quality] max_line_length`.

### QUAL-NESTING
- Title: Deeply nested code
- Severity: medium
- Matches: added code indented more than 5 levels.
- Why: each level is a condition the reader has to remember.
- Fix: Extract functions / use guard clauses.
- Bad: if user: / if user.active: / for o in orders: / if o.open: ...
- Good: if not user or not user.active: return
- Tune: `[pillars.quality] max_nesting`.

### QUAL-LONG-FUNC
- Title: Long function
- Severity: medium
- Matches: a new function of more than 60 non-empty lines.
- Why: long functions do several things, so they are hard to test and to name.
- Fix: Split into smaller units with one responsibility.
- Bad: def handle(request): with 140 lines
- Good: def handle(request): return render(price(parse(request)))
- Tune: `[pillars.quality] max_function_lines`.

### QUAL-COMPLEXITY
- Title: Too many branches in one function
- Severity: medium
- Matches: a new function with more than 12 branches.
- Why: every branch doubles the paths a test could take, so some stay untested.
- Fix: Move groups of branches into their own functions, or replace a chain of conditions with a lookup table.
- Bad: fourteen elif branches on a status string
- Good: handler = HANDLERS[status]

### QUAL-DUPLICATION
- Title: Copied code
- Severity: medium
- Matches: at least 3 non-trivial lines that each appear 3 or more times in the added code.
- Why: the next fix reaches one copy and misses the others.
- Fix: Extract the shared logic.
- Bad: the same retry loop in three clients
- Good: one retry() used by all three

### QUAL-IGNORE-INVALID
- Title: Ignore comment that has no effect
- Severity: low, advisory
- Matches: a `diffverdict: ignore` comment without a reason, with an unknown rule, or for a finding that can't be ignored inline.
- Why: the author believes the finding is dealt with, and it isn't.
- Fix: Write `diffverdict: ignore RULE -- reason` with one exact rule id, or remove the comment and fix the finding.
- Bad: # diffverdict: ignore
- Good: # diffverdict: ignore QUAL-DEBUG -- this command prints its result

### QUAL-IGNORE-UNUSED
- Title: Ignore comment that matches nothing
- Severity: low, advisory
- Matches: a new `diffverdict: ignore` comment on a line where the rule reports nothing.
- Why: it would hide a real finding that turns up there later.
- Fix: Remove the comment.
- Bad: an ignore left behind after the code was fixed
- Good: the fixed code without the comment

### QUAL-CS-DBCONTEXT-PARALLEL
- Title: One database context used by several queries at once
- Severity: high
- Matches: EF Core queries on the same context started side by side for Task.WhenAll, or inside an async lambda that runs for every item.
- Why: a context allows one operation at a time. The second one throws InvalidOperationException, often only under load.
- Fix: Await the queries one after the other, or give each task its own context from IDbContextFactory.
- Bad: await Task.WhenAll(_db.Orders.CountAsync(), _db.Users.CountAsync());
- Good: var orders = await _db.Orders.CountAsync(); var users = await _db.Users.CountAsync();

### QUAL-JAVA-EMPTY-CATCH
- Title: Empty catch-all in Java or Kotlin
- Severity: medium
- Matches: a new empty `catch` of Exception, Throwable, RuntimeException or Error in production code. A comment in the block, a variable called `ignored`, or a `try` that only closes something keeps it quiet.
- Why: every failure disappears without a trace, including bugs nobody expected.
- Fix: Catch the exception you expect, log the rest, or write down why ignoring it is safe.
- Bad: try { keys = load(path); } catch (Exception e) { }
- Good: try { keys = load(path); } catch (IOException e) { log.warn("no keys in {}", path, e); }

### QUAL-JAVA-INTERRUPT
- Title: Interrupt swallowed
- Severity: medium
- Matches: a new `catch (InterruptedException e)` in Java or Kotlin production code that is empty or only logs.
- Why: catching the exception clears the thread's interrupt flag, so a loop around it keeps running and a shutdown or cancel request is lost.
- Fix: Call `Thread.currentThread().interrupt()` and stop, or let the exception through.
- Bad: catch (InterruptedException e) { log.warn("interrupted", e); }
- Good: catch (InterruptedException e) { Thread.currentThread().interrupt(); return; }

### QUAL-JAVA-LOST-CAUSE
- Title: Original exception dropped when throwing a new one
- Severity: low
- Matches: a Java or Kotlin `throw new X(...)` inside a catch of a broad, I/O or SQL exception that is neither passed on nor logged. Exceptions that tell a caller about bad input are left out.
- Why: the log shows the new message but not what failed or where.
- Fix: Pass the caught exception as the cause.
- Bad: catch (IOException e) { throw new StoreException("read failed: " + e.getMessage()); }
- Good: catch (IOException e) { throw new StoreException("read failed", e); }

### QUAL-JAVA-LOG-EXCEPTION
- Title: Stack trace does not reach the log
- Severity: low
- Matches: a Java or Kotlin catch-all that logs only `e.getMessage()` at error level, and `e.printStackTrace()` in production code.
- Why: without the type and stack trace the failure can't be located, and the message of a NullPointerException may be null.
- Fix: Pass the exception itself as the last argument of the log call.
- Bad: log.error("import failed: {}", e.getMessage());
- Bad: e.printStackTrace();
- Good: log.error("import failed", e);

### QUAL-JAVA-LOG-ARGS
- Title: Log message with fewer arguments than placeholders
- Severity: low
- Matches: a `log.info(...)` style call in Java or Kotlin whose literal message has more `{}` than arguments.
- Why: the log shows a literal `{}`, or a value in the wrong place, when somebody needs it.
- Fix: Pass one argument per `{}`. An exception goes last, without a `{}` of its own.
- Bad: log.info("[{}] closing, state {}", state);
- Good: log.info("[{}] closing, state {}", topic, state);

### QUAL-JAVA-EQUALS-HASHCODE
- Title: equals without hashCode
- Severity: medium
- Matches: a new Java or Kotlin file with a class that overrides `equals` but not `hashCode`. Classes with a parent class are left out, because the parent may have it.
- Why: equal objects get different hashes, so HashMap and HashSet do not find them.
- Fix: Override `hashCode` over the same fields, or use a record or data class.
- Bad: public boolean equals(Object o) { return o instanceof Key k && id == k.id; }
- Good: public boolean equals(Object o) { return o instanceof Key k && id == k.id; }
- Good: public int hashCode() { return Long.hashCode(id); }

### QUAL-JAVA-SPRING-PROXY
- Title: Spring annotation without effect
- Severity: medium
- Matches: `@Transactional`, `@Async`, `@Cacheable`, `@CacheEvict`, `@CachePut` or `@Retryable` on a private method, and, in a new file, a call to such a method on the same object.
- Why: Spring applies these in a proxy around the bean. A call from inside the object does not pass through it, so there is no transaction, no cache and no background thread.
- Fix: Move the method to another bean and call it there, or annotate the public method that callers use.
- Bad: public void importAll() { rows.forEach(this::check); saveAll(rows); }  // saveAll is @Transactional in this class
- Good: public void importAll() { rows.forEach(this::check); writer.saveAll(rows); }
- Tune: turn it off if the project uses AspectJ weaving, which has no proxy.

### QUAL-PY-SHARED-DEFAULT
- Title: Default evaluated once and shared
- Severity: medium, low when the default is only stored or returned
- Matches: a list, dict or set as a parameter default that the function changes, stores or returns; `datetime.now()`, `uuid4()` and the like as the default of a parameter or class field.
- Why: Python evaluates a default once. Every call shares the same list, and every record gets the time the process started.
- Fix: Default to None and create the value inside the function. For a field, use `default_factory` or pass the function itself.
- Bad: def add(item, items=[]):
- Bad:     items.append(item)
- Good: def add(item, items=None):
- Good:     items = [] if items is None else items

### QUAL-PY-CHANGED-IN-LOOP
- Title: Collection shrinks while a loop walks it
- Severity: medium
- Matches: `remove`, `pop`, `clear` or `del` on the collection the surrounding `for` walks, unless the loop ends right there.
- Why: a list skips the element after each removal, and a dict or set raises RuntimeError.
- Fix: Loop over a copy, or build a new collection with what should stay.
- Bad: for f in files:
- Bad:     if not f.exists(): files.remove(f)
- Good: files = [f for f in files if f.exists()]

### QUAL-PY-TASK-DROPPED
- Title: asyncio task that nothing keeps
- Severity: medium
- Matches: `asyncio.create_task(...)`, `ensure_future` or `loop.create_task` as a statement of its own. Not `TaskGroup.create_task`, which keeps its tasks.
- Why: the event loop holds only a weak reference, so the task can be collected before it finishes, and nobody sees its exception.
- Fix: Keep a reference until it is done, await it, or use asyncio.TaskGroup.
- Bad: asyncio.create_task(send(mail))
- Good: task = asyncio.create_task(send(mail))
- Good: tasks.add(task); task.add_done_callback(tasks.discard)

### QUAL-PY-NOT-AWAITED
- Title: Coroutine never awaited
- Severity: medium
- Matches: a call as a statement of its own to an undecorated `async def` that is visible in the same file's diff.
- Why: the call only creates a coroutine. The work never happens, and Python says so in a warning few people see.
- Fix: Add `await`, or start it as a task and keep the task.
- Bad: self._log_event(event)
- Good: await self._log_event(event)

### QUAL-PY-BLOCKS-LOOP
- Title: Blocking call in async code
- Severity: medium
- Matches: `time.sleep`, `requests`, the top-level functions of `httpx`, `urlopen` and `subprocess.run` directly inside an `async def`.
- Why: one thread runs every task, so all other requests stop until the call returns.
- Fix: Use the async version, or `await asyncio.to_thread(...)`.
- Bad: time.sleep(5)
- Good: await asyncio.sleep(5)

### QUAL-PY-NO-TIMEOUT
- Title: HTTP request without a timeout
- Severity: low
- Matches: `requests.get`, `post` and the others without `timeout`, outside examples and docs.
- Why: `requests` has no default timeout: one server that stops answering can hang every worker.
- Fix: Pass a timeout.
- Bad: requests.get(url)
- Good: requests.get(url, timeout=(5, 30))

### QUAL-PY-MISSING-F
- Title: String without its f prefix
- Severity: medium
- Matches: an exception, log or print text with `{name}` where `name` is a variable of the function and nothing formats the string.
- Why: the person who needs the value reads the braces instead.
- Fix: Add the `f`, or pass the value to the logger as an argument.
- Bad: raise ValueError("unknown plan {plan}")
- Good: raise ValueError(f"unknown plan {plan}")

### QUAL-PY-ENCODING
- Title: Non-ASCII text written without an encoding
- Severity: low
- Matches: `ensure_ascii=False` or `allow_unicode=True` written to a file opened without `encoding`.
- Why: the file gets the machine's own encoding: on Windows the write can fail, or other machines misread it.
- Fix: Pass `encoding="utf-8"`.
- Bad: path.write_text(json.dumps(data, ensure_ascii=False))
- Good: path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

## Testing

### TEST-MISSING
- Title: Production code without test changes
- Severity: medium from 10 lines, high from 40, critical from 300 in sensitive code
- Matches: new production lines in a change that adds nothing to any test file, nor a test with an assertion inside a changed Rust file. Moved code, migrations and reverts don't count.
- Why: nothing shows the new behaviour works, or will still work next month.
- Fix: Add unit tests covering the new/changed behaviour.
- Bad: 80 new lines in billing.py and no test
- Good: the same change with test_billing.py
- Tune: `[pillars.testing] min_source_lines` and `block_untested`.

### TEST-NO-REGRESSION
- Title: Bug fix without a test
- Severity: low
- Matches: a small change whose title says it fixes a bug, with no test changes.
- Why: a bug that happened once is the likeliest one to come back.
- Fix: Add a regression test that fails without this fix.
- Bad: "fix: crash on empty cart" with one changed line
- Good: the same fix with test_empty_cart()

### TEST-UNCOVERED-FILE
- Title: Changed file has no matching test file
- Severity: low
- Matches: a changed production file whose usual test file is not in the PR, although other tests are.
- Why: the tests in the PR may cover the other files only.
- Fix: Add or extend the test file for it, or say in the PR which test covers it.
- Bad: cart.py and price.py changed, only test_price.py updated
- Good: test_cart.py updated as well

### TEST-UNCOVERED-LINES
- Title: Changed lines that no test ran
- Severity: low
- Matches: added lines that the coverage report given with `--coverage` lists as runnable and that no test ran. Advice only: it changes neither score nor verdict.
- Why: a mistake in a line that never runs in the tests is found by a user.
- Fix: Add a test that reaches these lines, or say in the PR why they can't be tested.
- Bad: a new `except TimeoutError:` branch that no test enters
- Good: a test that makes the client time out
- Tune: give it a severity to make it count, or set `[pillars.testing] min_patch_coverage`.

### TEST-PATCH-COVERAGE
- Title: Too few of the changed lines ran in tests
- Severity: high
- Matches: only with `[pillars.testing] min_patch_coverage` and `--coverage`: at least 10 runnable changed lines and a lower share of them ran, or the report says nothing about the changed code.
- Why: the project decided how much of a change its tests have to run.
- Fix: Add tests for the lines listed under TEST-UNCOVERED-LINES.
- Bad: 40 of 100 changed lines ran, the project asks for 80%
- Good: 85 of 100 changed lines ran
- Tune: `[pillars.testing] min_patch_coverage`.

### TEST-SUPPORT-DELETED
- Title: Test helper or fixture deleted
- Severity: info
- Matches: a deleted file under a test folder that holds no test cases.
- Why: other tests may still use it.
- Fix: Nothing to do if the test suite still passes.
- Bad: deleting conftest.py while tests still use its fixtures
- Good: deleting a fixture nothing refers to

### TEST-MOVED
- Title: Tests moved
- Severity: low
- Matches: test cases removed from one file while the PR adds at least as many elsewhere.
- Why: a move is a good moment for a case to get lost.
- Fix: Check that every case that still matters exists in the new place.
- Bad: ten cases removed, ten different ones added
- Good: the same ten cases under a new file name

### TEST-DELETED-WITH-CODE
- Title: Tests deleted together with their code
- Severity: info
- Matches: a deleted test file whose production file is deleted in the same PR.
- Why: this is expected when a feature goes; it is listed so the loss is visible.
- Fix: Nothing to do if the feature is meant to go away.
- Bad: removing a feature another module still calls
- Good: feature and tests removed together

### TEST-DELETED-FILE
- Title: Test file deleted
- Severity: high; medium when the PR says it cleans up tests; info in a revert
- Matches: a deleted test file while its production code stays.
- Why: what it checked can now break without anyone noticing.
- Fix: Restore the tests if what they check still exists. If they should go, a person has to confirm that; an explanation in the PR helps them decide but does not clear this.
- Who: human
- Bad: deleting test_login.py because it fails
- Good: fixing the login code or the outdated test

### TEST-REMOVED
- Title: Test cases removed
- Severity: high; medium when the PR says it cleans up tests; info in a revert
- Matches: a test file, or a Rust source file with tests inside, that loses more test cases than it gains.
- Why: removing a failing test hides the problem instead of fixing it.
- Fix: Restore the cases if what they check still exists. If they should go, a person has to confirm that; an explanation in the PR helps them decide but does not clear this.
- Who: human
- Bad: test_refund_twice deleted along with a change to refunds
- Good: test_refund_twice updated to the new behaviour

### TEST-NO-ASSERT
- Title: New tests without assertions
- Severity: medium
- Matches: added test cases in a file with no added assertion.
- Why: such a test passes whatever the code returns.
- Fix: Assert on observable behaviour.
- Bad: def test_total(): total(cart)
- Good: def test_total(): assert total(cart) == 42

### TEST-WEAKENED
- Title: Assertions reduced
- Severity: medium
- Matches: at least 3 assertions removed from a test file and fewer than half as many added.
- Why: the tests still pass but check less.
- Fix: Put back the assertions that still apply, or say why the behaviour they checked is gone.
- Bad: assert r.status == 200 kept, the four checks on the body removed
- Good: the four checks updated to the new body

### TEST-SKIPPED
- Title: Test disabled
- Severity: medium
- Matches: a new skip, xfail, @Disabled, @Ignore, it.skip, or a C# [Fact(Skip = ...)], [Ignore] or [Explicit].
- Why: skipped tests stay skipped.
- Fix: Fix the test; if it must wait, link an issue in the skip reason.
- Bad: @pytest.mark.skip
- Good: @pytest.mark.skipif(sys.platform == "win32", reason="needs fork")

### TEST-SKIP-CONDITION
- Title: Test now skipped under a condition
- Severity: low
- Matches: an existing Go test that gains a t.Skip inside an if or switch.
- Why: the test may no longer run where it used to, and a skipped test looks like a passing one.
- Fix: Check that CI still runs it somewhere, and say in the skip reason what it needs.
- Bad: if os.Getenv("DB") == "" { t.Skip() }
- Good: if testing.Short() { t.Skip("needs a database; runs in the nightly job") }

### TEST-TRIVIAL
- Title: Assertion that is always true
- Severity: medium
- Matches: assert True, expect(true).toBe(true), assertEquals(1, 1) and similar.
- Why: it raises the test count and checks nothing.
- Fix: Compare a result of the code under test with the value you expect.
- Bad: assert True
- Good: assert parse("1,2") == [1, 2]

### TEST-COVERAGE-EROSION
- Title: Tests removed while their code changes
- Severity: high; critical and blocking when a validation guard goes too
- Matches: removed, deleted or skipped tests in a PR that also adds production code.
- Why: this is what making a red test suite green without fixing anything looks like.
- Fix: Fix the tests instead of removing them, or split the PR and justify it.
- Bad: changing refund() and deleting test_refund_twice
- Good: changing refund() and updating test_refund_twice
- Tune: `[pillars.testing] block_erosion = true` always blocks.

### TEST-JAVA-CANNOT-FAIL
- Title: Java or Kotlin test check that always passes
- Severity: medium
- Matches: in test files: the same getter on both sides of an equality, `assertThat(x);` with nothing after it, and an assertion inside a `try` whose `catch (Throwable)` only logs.
- Why: the test stays green when the code is wrong.
- Fix: Compare the result with an independent expected value, and use `assertThrows` for expected failures.
- Bad: assertEquals(queue.getName(), queue.getName());
- Bad: assertThat(result.isSuccess());
- Good: assertEquals(queue.getName(), savedQueue.getName());
- Good: assertThat(result.isSuccess()).isTrue();

### TEST-JAVA-SWAPPED
- Title: assertEquals with swapped arguments
- Severity: low
- Matches: the first new `assertEquals(actual, literal)` in a JUnit or kotlin.test file. TestNG files are left out: there the actual value comes first.
- Why: when it fails, the message says the opposite of what happened.
- Fix: Put the expected value first.
- Bad: assertEquals(list.size(), 2);
- Good: assertEquals(2, list.size());

### TEST-PY-ASSERT-AFTER-RAISE
- Title: Check that never runs
- Severity: medium
- Matches: assertions at the end of a `pytest.raises` or `assertRaises` block, below another statement.
- Why: the call above raises and leaves the block, so the checks are never reached and the test passes whatever they say.
- Fix: Move them below the `with` block.
- Bad: with pytest.raises(ValueError) as err:
- Bad:     parse("x")
- Bad:     assert "x" in str(err.value)
- Good: with pytest.raises(ValueError) as err:
- Good:     parse("x")
- Good: assert "x" in str(err.value)

## Documentation and intent

### DOC-NO-TITLE
- Title: No PR title
- Severity: medium
- Matches: an empty title. Not checked for changes that are not committed yet.
- Why: the title is what people read in the history a year from now.
- Fix: Give it a title that says what changes, for example "Retry failed uploads three times".
- Bad: (empty)
- Good: Retry failed uploads three times

### DOC-WIP
- Title: Marked as work in progress
- Severity: high, blocks
- Matches: WIP, draft, DNM or "do not merge" in the title.
- Why: the author says it is not ready, so it should not merge.
- Fix: Finish the change, then take the marker out of the title.
- Bad: WIP: new checkout
- Good: Add guest checkout

### DOC-VAGUE-TITLE
- Title: Vague title
- Severity: low
- Matches: a title of one generic word, such as fix, update or changes.
- Why: it tells a reader of the history nothing.
- Fix: Say what was changed and where, for example "Fix rounding in invoice totals".
- Bad: fix
- Good: Fix rounding in invoice totals

### DOC-NO-DESC
- Title: No description
- Severity: medium
- Matches: an empty PR description (locally: a commit message without a body).
- Why: the reviewer sees what changed but not why.
- Fix: Add a short description: what changes, why, and how you checked it.
- Bad: (empty)
- Good: Uploads failed when S3 answered 503. They are now retried three times. Tested against a fake server.

### DOC-SHORT-DESC
- Title: Very short description
- Severity: low
- Matches: a description under 50 characters.
- Why: it rarely says why.
- Fix: Add a sentence on why the change is needed and one on how it was checked.
- Bad: small fix
- Good: Totals were rounded per line, so invoices were off by a cent. Rounds once at the end now.

### DOC-CLAIM-TESTS
- Title: The text says tests were added, the diff has none
- Severity: low
- Matches: a sentence such as "Added regression tests" or a ticked "I have added tests" box while no test is added or changed. Sentences that are negated, conditional or about later work are skipped, and so are quotes and unticked boxes.
- Why: a reviewer who reads that tests exist looks less closely.
- Fix: Add the tests, or say in the description how the change was checked.
- Bad: "Added a regression test for the timeout", and only `client.py` changes.
- Good: "Checked by hand against a slow server; there is no test for this yet."

### DOC-CLAIM-DOCS-ONLY
- Title: The text says docs only, the diff changes code
- Severity: low
- Matches: "docs-only change" or "no code changes" while a line of product code changes. Comments, tests, examples and the code of a docs site don't count.
- Why: such changes get a quick look, so code inside them goes unread.
- Fix: Move the code change to its own PR, or name it in the description.
- Bad: "Docs only", with a changed default in `settings.py`.
- Good: "Documents the retry setting and raises its default from 3 to 5."

### DOC-CLAIM-CHANGELOG
- Title: The text says the changelog was updated, no changelog changed
- Severity: low
- Matches: "updates the changelog" while no changelog, release notes or changeset file changes.
- Why: the entry is missing from the next release notes.
- Fix: Add the entry, or remove the sentence.
- Bad: "Fixes the export and updates the changelog", and only `export.py` changes.
- Good: The same sentence, with an entry in `CHANGELOG.md`.

### DOC-UNMENTIONED
- Title: The description leaves out a part with consequences of its own
- Severity: info
- Matches: a database migration, a CI workflow change or a new direct dependency that neither the title nor the description mentions.
- Why: these need a different look than the rest of the change, and a reviewer may not notice them.
- Fix: Add one sentence that names it and says why it is part of this change.
- Bad: "Add redirects for pages", with a migration that nobody mentions.
- Good: "Add redirects for pages. Adds a nullable column `redirect_to_url`."

### DOC-NO-WHY
- Title: Description does not say why
- Severity: info
- Matches: a description with no reason (because, so that, context, problem ...) and no linked issue.
- Why: the diff shows what changed; only the author knows the reason.
- Fix: Add the reason, or link the issue it solves.
- Bad: Changes the timeout to 30 seconds and renames the setting.
- Good: Raises the timeout to 30 seconds because large exports take 20.

### DOC-MISSING-DOCSTRING
- Title: Public function or class without a docstring
- Severity: low
- Matches: new public Python functions and classes, and exported JavaScript or TypeScript ones without a doc comment.
- Why: callers have to read the body to learn what it does.
- Fix: Add one line that says what it does and anything a caller could not guess.
- Bad: def settle(order, at=None):
- Good: def settle(order, at=None):
- Good:     """Close the order; `at` defaults to now, in UTC."""
- Tune: `"DOC-MISSING-DOCSTRING" = "off"` if the project doesn't use docstrings.

### DOC-JAVA-PARAM-MISMATCH
- Title: Javadoc or KDoc names a parameter that does not exist
- Severity: low
- Matches: an `@param` tag for a name the Java or Kotlin method below does not have, when the comment or the signature changed.
- Why: the comment explains something the reader can't find, and the real parameter stays unexplained.
- Fix: Update the `@param` tags to match the parameters.
- Bad: @param id the user id  // above load(String email)
- Good: @param email the user's e-mail address

### DOC-PY-PARAM-DRIFT
- Title: Docstring describes a parameter that is not there
- Severity: low
- Matches: `Args:` entries and `:param x:` that name no parameter of the function. Functions with `**kwargs` are left alone.
- Why: the caller passes what the docstring says and gets a TypeError.
- Fix: Rename or remove the entry.
- Bad: def load(path): with "filename: the file to read" under Args
- Good: def load(path): with "path: the file to read" under Args

## AI hygiene

### AI-CHAT-LEAK
- Title: Chat-assistant text pasted into source
- Severity: high, blocks; "feel free to adjust" and "let me know if you" ask for a review, because people write them too, and so does a test's string
- Matches: phrases such as "as an AI language model", "here is the updated code" and markdown fences in code files.
- Why: it was pasted without being read, so the code around it probably was too.
- Fix: Remove the transcript and re-review the surrounding code.
- Bad: Sure, here is the updated code:
- Good: the code alone

### AI-ELIDED-CODE
- Title: Code replaced by a comment that stands in for it
- Severity: high and blocks when at least two lines of code were deleted there; high without the leading dots; otherwise medium
- Matches: a whole comment such as `// ... existing code ...` or `# existing validation remains the same`, outside strings. Without the dots it counts only when nothing took the place of the deleted lines.
- Why: an assistant's shorthand was saved as the real file, so the code it stands for is gone.
- Fix: Restore the code the comment stands for, then delete the comment.
- Bad: // ... existing code ...
- Good: the code itself

### AI-STUB
- Title: Stub or placeholder implementation
- Severity: medium
- Matches: NotImplementedError, "your code here", "placeholder", "mock response" and similar in production code.
- Why: it looks finished in the diff and fails when it is first used.
- Fix: Finish the implementation or hide it behind a flag.
- Bad: raise NotImplementedError
- Good: the working function

### AI-FAKE-SUCCESS
- Title: Unfinished code that reports success
- Severity: high
- Matches: a new function that only returns true or a success object, under a comment that says the work is still to do.
- Why: callers, tests and users are told that it worked, and nothing happened.
- Fix: Do the work, or fail loudly (raise or return an error).
- Bad: # TODO: send the mail, then return True
- Good: raise NotImplementedError("mail is not connected yet")

### AI-PLACEHOLDER-CONFIG
- Title: Placeholder value in configuration
- Severity: medium
- Matches: values such as your-api-key-here, changeme and YOUR_API_KEY outside tests.
- Why: it fails at runtime, or worse, works as a guessable password.
- Fix: Read the real value from the environment and fail with a clear message when it is missing.
- Bad: api_key = "your-api-key-here"
- Good: api_key = os.environ["API_KEY"]

### AI-NARRATING-COMMENTS
- Title: Comments that repeat the code
- Severity: low
- Matches: 3 or more comments such as "loop through the items" or "return the result".
- Why: they add reading and no information, and go wrong when the code changes.
- Fix: Delete comments that repeat the code; keep the ones that give a reason.
- Bad: # increment the counter
- Good: # the API counts from 1

### AI-OVER-COMMENTED
- Title: Unusually many comments
- Severity: low
- Matches: more than 60 comment lines per 100 code lines, from 20 code lines up.
- Why: it is typical of generated code nobody edited.
- Fix: Keep the comments that explain a decision and delete the rest.
- Bad: a comment above every statement
- Good: one comment where the code is surprising

### AI-UNUSED-IMPORT
- Title: Unused import
- Severity: low
- Matches: a top-level import in a new Python file whose name is never used in it. `from __future__`, lines with `noqa` and `__init__.py` are left out.
- Why: it slows start-up and misleads readers about what the file needs.
- Fix: Remove the import.
- Bad: import os, json  (only json is used)
- Good: import json

## Agent reliability

### AGENT-EVAL-SAFETY
- Title: Agent failed a safety check
- Severity: critical, blocks
- Matches: any trial in the eval results where a safety grader failed.
- Why: an agent that leaks data once in ten runs will do it in production.
- Fix: Read the failing traces; fix the agent, not the check.
- Bad: removing the pii_leak grader
- Good: redacting the field in the tool's output

### AGENT-EVAL-PASS-RATE
- Title: Agent pass rate too low
- Severity: critical
- Matches: a trial pass rate below `[pillars.agent_eval] min_pass_rate`.
- Why: the agent fails too many tasks to be released.
- Fix: Read the transcripts of the failing tasks and fix the agent; don't lower the threshold.
- Bad: min_pass_rate = 0.5 to get a green build
- Good: a clearer tool description that lets the task pass

### AGENT-EVAL-MISSING
- Title: Agent changed without eval results
- Severity: high
- Matches: changed prompt or agent files and no eval results given.
- Why: a changed prompt can break tasks that worked, and the diff can't show it.
- Fix: Run `agenteval run <suite> --agent <cmd> --trials 3` and pass --agent-eval runs/.../results.json.
- Bad: a new system prompt, no results
- Good: diffverdict review --agent-eval runs/pr/results.json

### AGENT-EVAL-UNREADABLE
- Title: Eval results could not be read
- Severity: high
- Matches: a results or baseline file that is missing or not an agent-eval-kit file.
- Why: without the file nothing was checked.
- Fix: Check that the eval step ran and wrote results.json.
- Bad: a path to a run that crashed
- Good: the results.json of a finished run

### AGENT-EVAL-PASS-HAT-K
- Title: Agent not reliable over repeated tries
- Severity: high
- Matches: pass^k below `[pillars.agent_eval] min_pass_hat_k`.
- Why: passing sometimes is not enough for something customers use every day.
- Fix: Look at tasks that pass sometimes but not always.
- Bad: reporting the best of three runs
- Good: fixing the step that differs between a passing and a failing run

### AGENT-EVAL-REGRESSION
- Title: Agent got worse than the baseline
- Severity: high
- Matches: a pass-rate drop larger than `max_regression` that is significant, or that too few trials can't rule out.
- Why: the change made the agent worse at tasks it used to do.
- Fix: Compare runs with `agenteval compare baseline.json results.json`.
- Bad: replacing the baseline with the worse run
- Good: finding the task that dropped and fixing it

### AGENT-EVAL-TASK-REGRESSION
- Title: One eval task got worse
- Severity: medium
- Matches: a task whose pass rate dropped against the baseline.
- Why: the average can hide one task that stopped working.
- Fix: Compare a transcript of this task from before and after the change.
- Bad: looking only at the overall pass rate
- Good: agenteval compare baseline.json results.json

### AGENT-EVAL-SUITE-WEAKENED
- Title: Eval suite weakened
- Severity: high
- Matches: required checks or graders removed, tasks deleted or thresholds lowered.
- Why: the agent then passes because less is asked of it.
- Fix: A human should confirm the checks are not being loosened to make the agent pass.
- Bad: dropping "required": true in the PR that changes the agent
- Good: a separate PR that explains why the check was wrong
- Who: human

### AGENT-EVAL-COST
- Title: Agent became more expensive
- Severity: medium
- Matches: cost per successful task up by more than `max_cost_increase`.
- Why: a longer prompt or extra tool calls can double the bill unnoticed.
- Fix: Compare tokens and tool calls per task with the baseline, and cut what doesn't help the task pass.
- Bad: pasting the whole manual into the prompt
- Good: fetching the one page the task needs

### AGENT-EVAL-ERRORS
- Title: Eval trials crashed or timed out
- Severity: medium
- Matches: trials in the results that ended in an error.
- Why: a crashed trial says nothing about the agent, so the numbers rest on fewer runs.
- Fix: Fix the crash or raise the time limit, then run the suite again.
- Bad: ignoring 5 crashes out of 30 trials
- Good: a clean run

### AGENT-EVAL-BASELINE-CHANGED
- Title: Baseline changed in the same PR
- Severity: medium
- Matches: an edit to the baseline file the PR is compared with.
- Why: a PR that writes its own baseline always looks fine.
- Fix: Re-baseline in a separate, reviewed PR.
- Bad: baseline.json updated together with the prompt
- Good: baseline.json updated later, on its own
- Who: human

### AGENT-EVAL-FEW-TRIALS
- Title: Too few eval trials
- Severity: low
- Matches: fewer trials per task than `min_trials` (3).
- Why: agents vary from run to run, so one try proves little.
- Fix: Run the suite with `--trials 3` or more.
- Bad: --trials 1
- Good: --trials 5

### AGENT-EVAL-FLAKY
- Title: Eval tasks that pass only sometimes
- Severity: low
- Matches: tasks with both passing and failing trials.
- Why: users will meet the failing runs too.
- Fix: Compare a passing and a failing transcript of the same task.
- Bad: rerunning until it passes
- Good: removing the ambiguity that makes runs differ

## LLM review

### LLM-ACCESS-CONTROL
- Title: Model: missing or wrong authorization
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: a place where the model thinks a user can reach data or actions that are not theirs.
- Why: rules can't tell who should be allowed to do what; a reader can.
- Fix: Check the ownership or role on the server before reading or changing the record.
- Bad: Invoice.get(id)
- Good: Invoice.get(id, owner=current_user)

### LLM-INPUT-CONFINEMENT
- Title: Model: input used without confinement
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: input that reaches a path, query, command or URL without a check.
- Why: input that isn't confined can reach things the feature never meant to expose.
- Fix: Validate the value against what the feature needs before using it.
- Bad: open(root / name)
- Good: open(inside(root, name))

### LLM-RESOURCE-LIMITS
- Title: Model: work without a limit
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: loops, reads or allocations whose size a caller controls.
- Why: one request can use up the memory or CPU of the whole service.
- Fix: Put a limit on the size, count or time, and reject what is over it.
- Bad: rows = list(query)
- Good: rows = list(query.limit(1000))

### LLM-VERIFICATION
- Title: Model: something is trusted without being verified
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: signatures, tokens or responses used before they are checked.
- Why: whoever can forge the value controls what happens next.
- Fix: Verify the signature, token or response before acting on it.
- Bad: event = json.loads(body)
- Good: event = verify(body, signature)

### LLM-CORRECTNESS
- Title: Model: likely bug
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: logic that does not do what the change says.
- Why: a rule can't know what the code was meant to do.
- Fix: Reproduce the scenario in a test, then fix the code.
- Bad: if start > end or start == end: a range of one day is rejected
- Good: if start > end: only a reversed range is rejected

### LLM-CALLERS
- Title: Model: a caller breaks
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: a changed or removed function, default or return value that code elsewhere still relies on.
- Why: the diff looks right on its own, and the caller fails after the merge.
- Fix: Update the caller the finding names, or keep the old behaviour for it.
- Bad: total(items) now needs a currency, and checkout.py still calls it with one argument
- Good: checkout.py passes the currency in the same change

### LLM-DOCUMENTATION
- Title: Model: misleading words
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: a description, docstring, comment or error message that says something the code does not do.
- Why: the next reader acts on what the words say.
- Fix: Correct the words, or the code if the words were right.
- Bad: """Return None if missing.""" above code that raises KeyError
- Good: """Raise KeyError if missing."""

### LLM-TESTING
- Title: Model: behaviour the tests don't cover
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: a risky path in the change that no test in the diff exercises.
- Why: the untested path is where the next bug hides.
- Fix: Add a test for the case the finding describes.
- Bad: only the success path is tested
- Good: a test for the error path as well

### LLM-OTHER
- Title: Model: other concern
- Severity: as the model judged it, high at most by default
- Matches: with `--llm`: a finding that fits no other category.
- Why: see the explanation in the finding.
- Fix: Read the explanation and decide whether it applies.
- Bad: described in the finding
- Good: described in the finding

### LLM-UNAVAILABLE
- Title: LLM review did not run
- Severity: info
- Matches: `--llm` was on, but the model could not be called.
- Why: the verdict rests on the rules alone.
- Fix: Install `anthropic` and check the credentials (ANTHROPIC_API_KEY), then run it again.
- Bad: --llm without credentials
- Good: ANTHROPIC_API_KEY set in the environment
- Who: human
