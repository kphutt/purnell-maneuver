# Agent identity: the Workload Authorization Grant, and how the gate would use it

Status: a design page. The identity check it describes is not built, and the backlog row (a numbered
work item) that would build it, PM-241, is deferred until one gate serves more than one agent. For now
the run id is the agent's identity, since each run has its own gate and its own key. One step is
built: a [job's template](../../lab/jobs/README.md) sets a run's allowed calls from its task, for runs that `start_job` starts. The rows, PM-241 and PM-242 (the templates), are in the
[backlog](../../purnell-maneuver-backlog.md) or, once closed, its [archive](../../purnell-maneuver-archive.md). Part 3 below
settles one choice PM-241 needs: the lab gate also plays the authorization server.

In this lab, an AI agent runs one task at a time, and each such run gets its own **gate**: a program
that sits between the agent and the services it calls, and checks every call against the run's
[permission-slip](../research/terms.md), the list of calls the agent may make in that run. The slip
travels inside a signed token that the agent sends with each call. But the gate cannot tell which
agent sent a call. It sees only that token, and any program holding a copy of it looks the same.

The [Workload Authorization Grant](https://datatracker.ietf.org/doc/html/draft-carleton-workload-authz-grant-02)
is a proposal for how a platform vouches for each agent it runs: the agent carries a short-lived,
signed note naming it, and trades that note for an access token at the authorization server of each service it calls. AI agents are the
proposal's motivating case, though it covers any program a platform runs. This page explains the
proposal, what it leaves out, and how the lab gate would use it.

The proposal is an Internet-Draft: a working document of the IETF, the body that develops internet
standards. This page reads version -02, dated 2 November 2026. It is an individual draft (its authors'
own proposal, not taken up by an IETF working group), and it is meant to be published as
Informational, that is, published for information rather than as an IETF standard. It calls itself
"an early, exploratory individual draft" and says every part of it may change or be withdrawn. Its
text and issue tracker live in its [spec repo](https://github.com/pcarleton/draft-carleton-workload-authz-grant).
On this page, "§" points into the draft, and "Part" points to this page's own numbered parts.
When this page says the draft says "must", "should" or "may", that carries the draft's MUST, SHOULD
or MAY (the capitalised keywords of RFC 2119 and RFC 8174): a hard rule, a strong recommendation,
or a permission.

## Part 1. What the grant is

### The problem it answers

Many services hand out access with **OAuth** ([RFC 6749](https://www.rfc-editor.org/rfc/rfc6749)), the
common framework for this. A program asks the service's **authorization server**, the server that
issues access tokens for the service under its own rules, for an **access token**: a string the program then sends with each
call, to show the service it may make that call. The program asks at the authorization server's
**token endpoint**, the URL that hands tokens out. Before a program can ask, someone usually registers
it at the authorization server as a **client**, which gives it a client id and often a secret.

A platform that runs AI agents may start and stop many of them for each customer: one per chat
channel, code repository or pipeline. Registering each one at every service it uses is too much work.
In practice, the draft says, every agent of an installation ends up sharing one credential, and a
service can no longer tell which agent did what (§1).

### The parts

- The **platform** runs the agents. It creates each one and removes it.
- The **workload identity provider** is the part of the platform that signs grants. This page calls it
  the **signer**. (A workload is any program running on a platform. An agent is the case the draft has
  in mind.)
- The **authorization server**, as above.
- The **resource server** is the service itself: the API that takes calls carrying an access token.

Each signer and each authorization server has an **issuer identifier**: an `https` URL that names it,
with no query or fragment. The draft sets this rule for the signer (§5.1); an authorization server's
issuer identifier follows the same rule from [RFC 8414 §2](https://www.rfc-editor.org/rfc/rfc8414#section-2).

### Step by step

1. **Once per signer and authorization server.** An administrator of the authorization server tells it
   to trust the signer. This **registration** records the signer's issuer identifier and its public
   keys, or where to fetch them, and, for a signer that shares its issuer identifier with others, the
   name of the claim that tells it apart and that claim's value for this signer (§2, §6.3). The authorization server learns nothing about any single agent. It
   is not a client registration: it yields no client id and no client credential (§2, §6).
2. **Once per agent.** The platform creates an agent and gives it an **agent identifier**. The id is
   opaque (it carries no meaning of its own), must be unique among the signer's agents, and must never
   be reused for a different agent. It is compared exactly, case included. Nothing is sent to the
   authorization server or the service. They have no need to know the id in advance, because the
   signer's signature will vouch for it (§3, §4).
3. **Each time the agent wants access, it gets a grant.** The signer signs a **grant** that names the
   agent. The grant is a signed JWT (JSON Web Token, [RFC 7519](https://www.rfc-editor.org/rfc/rfc7519)):
   a small JSON **header** (which says what kind of token it is and which signing algorithm, `alg`,
   was used), a JSON body and a signature over the encoded header and body, all three base64url-encoded and
   joined by dots. Each field of the body
   is called a **claim**. The grant should be short-lived. How the agent gets it from the signer is
   left open (§5). Its fields (§5.1):

   | Field | What it holds |
   |---|---|
   | `typ` (in the header) | `oauth-wag+jwt`. The signer must use that type for no other kind of JWT, so a verifier that checks `typ` cannot be fooled by some other JWT from the same signer, made for another purpose, passed off as a grant ([RFC 8725 §3.11](https://www.rfc-editor.org/rfc/rfc8725#section-3.11)). The value is a media type (a standard label for a kind of content, like `application/json`), so by [RFC 7515 §4.1.9](https://www.rfc-editor.org/rfc/rfc7515#section-4.1.9) it is compared ignoring case, and `application/oauth-wag+jwt` counts too. |
   | `iss` (issuer) | The signer's issuer identifier. |
   | `sub` (subject) | The agent identifier. |
   | `aud` (audience) | The authorization server this grant is for, as a single value. The authorization server must accept a grant whose `aud` is its own issuer identifier. It may also accept one whose `aud` is its token endpoint's URL. |
   | `exp`, `iat` | When the grant expires, and when it was issued. |
   | `jti` (JWT id) | An id for this one grant, so a grant used twice can be spotted (Part 5). |
   | `scope` (optional) | The kinds of access the signer asserts for this request. The authorization server decides which, if any, to grant. |
   | `nickname` (optional) | A name for people to read. It is free text, so it can copy another agent's name. It must never be used to decide access or to identify an agent (§5.1, §10). |

   `iss`, `sub`, `aud`, `exp`, `iat` and `jti` are standard JWT claims, and all six are required. The
   signer may add other claims about the agent, such as a team name.
4. **The agent asks for an access token.** It sends the grant to the authorization server's token
   endpoint in an ordinary OAuth token request, using the JWT grant type of
   [RFC 7523](https://www.rfc-editor.org/rfc/rfc7523). The draft recommends that it name the service
   it wants in a `resource` parameter ([RFC 8707](https://www.rfc-editor.org/rfc/rfc8707)), and an
   authorization server may refuse a request without one, with `invalid_target`. The grant goes in the request's `assertion`
   parameter. The agent may leave out client authentication (§5; RFC 7523 §3.1 leaves that to the
   authorization server), and the draft gives a `client_id`
   no meaning (§5). The grant names the agent, but as a bearer credential it does not prove the
   presenter is that agent (Part 5).
5. **The authorization server checks the grant.** Among other checks, it refuses the grant unless:
   - the `typ` is `oauth-wag+jwt` (§5.1, §6.1);
   - the grant matches exactly one registration (the authorization server must set its registrations
     up so that no grant can match two, or it could not tell whose rules apply, or whose agent the `sub` names), by its `iss` compared exactly and, where the
     registration names a tenant claim (below), that claim's value (§6.1, §6.3);
   - the signature verifies under that registration's keys, and never under a key, or a link to a key,
     that the grant itself carries (§6.1). Otherwise anyone could sign a grant with their own key and
     attach it;
   - the `aud` names this authorization server (§5.1, RFC 7523 §3);
   - the grant has not expired (RFC 7523 §3, RFC 7519 §4.1.4).

   An agent it has never seen is not refused for being new. That is the point of the grant: trust is
   set up once per signer, not once per agent.
6. **The authorization server issues an access token under its own rules.** What the agent may reach
   is its decision. Its rules may read the grant's claims, but never the nickname (§5.1, §6.2, §10). It should
   limit the access token to the named service. It must not issue a refresh token (a token that gets
   new access tokens later), and the access token should not outlive the grant by much (§5).
7. **The agent calls the service** with the access token.

```mermaid
sequenceDiagram
  participant S as Signer (on the platform)
  participant A as Agent
  participant AS as Authorization server
  participant R as Service
  Note over AS: Once: an administrator registers the signer's issuer id and keys
  Note over S,A: Once per agent: the platform gives the agent its id
  S->>A: grant (signed JWT: iss, sub, aud, exp, iat, jti)
  A->>AS: token request with the grant
  AS->>AS: the checks in step 5
  AS->>A: access token
  A->>R: call + access token
```

### Signer and agent id, always together

An authorization server tells agents apart by the signer and the agent id **together**, and must never
key its records on the agent id alone (§4). Two signers can each have an agent called `agent-1`, and
they are different agents. The same goes for `jti`: nothing stops one signer reusing another's `jti` values, so
if records of used `jti` values were shared across signers, one signer could block another's real grants. So the authorization server reads a grant's `sub` and `jti` only inside
the registration the grant matched (§6.1): `agent-1` under one registration and `agent-1` under
another are different agents. A signer shared by several customers (below) has one registration per
customer, so the same holds between them. Other claims, such as `roles`, are scoped the same way: a
value from one signer must not be taken to mean the same as a similar value from another (§6.2).

One wrinkle: a hosted platform may sign grants for many customers under one issuer identifier. Then
each customer's slice, called a **tenant**, gets its own registration, told apart by a claim naming
the tenant (§6.3). There, "the signer" means the issuer identifier plus that tenant claim. The draft
recommends a separate issuer identifier per tenant. Where tenants share one, a claim in the grant tells them
apart, and the draft recommends naming it `tenant`, the claim defined by ID-JAG (an OAuth working-group
draft for a JWT grant an identity provider issues in exchange for a person's identity assertion), for interoperability (§6.3). Separately, a claim that tells tenants apart is only as
trustworthy as the shared signer that writes it, and a registration for a shared issuer that names
no tenant claim trusts every customer under it (§10). The lab has
one signer and no tenants.

## Part 2. What the draft covers, and what it leaves out

The draft covers the grant's format, the token request, how the authorization server checks a grant,
signers that share an issuer (§6.3), which errors it returns (§7), and how an authorization server says
it supports the grant (§8). The table lists what it leaves to others.

| Topic | The draft's stance |
|---|---|
| Acting for a person | Out of scope. The draft covers agents acting on their own behalf. Access on behalf of a user is out of scope, though the grant is meant to compose with delegation schemes in which the agent is the actor for a person or another party (Abstract). |
| How a platform comes to be trusted | Out of scope. How a registration comes to exist, and who may create one, are left to each deployment (§2, §6, §10). |
| How an agent gets its grant | Out of scope, apart from naming a token type to use if the platform hands out grants by token exchange, an OAuth way to trade one token for another ([RFC 8693](https://www.rfc-editor.org/rfc/rfc8693)) (§5). |
| What an agent may do once let in | Left to the authorization server's own rules. Which claims a signer sends, and what access they earn, are out of scope (§1, §6.2). §6.2.1 gives an example of one claim earning different access at different services: a `roles` claim names a team, a ticket tracker turns it into reading and commenting on tickets, only in the team's projects, and a log service turns it into exactly the access the team has there. |
| A person's approval of each agent | Removed on purpose. No administrator acts per agent, and an authorization server must not require a client registration per agent (§5). Since every new agent adds stored state at the authorization server, it can cap how many new agents one registration can bring: a limit on numbers, not an approval of each (§10). Who answers for an agent is an open question (Part 5). |
| Checks on each call | Not addressed. Beyond limiting the access token to the named service (§5), the draft ends when the token is issued. It does not say how the service checks a call, or whether the service learns which agent is calling. Issue [#38](https://github.com/pcarleton/draft-carleton-workload-authz-grant/issues/38) asks that the service be able to learn the signer (its issuer identifier, plus the tenant claim where one is used) and agent id, in the access token or by asking the authorization server. |
| Audit records | Not addressed. The draft's motive is that each agent's actions can be traced to it (§1), but it does not say what anyone records. Issue [#38](https://github.com/pcarleton/draft-carleton-workload-authz-grant/issues/38)'s opening post proposes recording the signer, agent id and `jti` against each access token. |
| Revocation | Not addressed: the draft defines no way to cut off one agent or one token early. This page's reading of what remains: the signer stops signing grants for that agent, the authorization server's own rules refuse that signer and agent id, and short lifetimes run out. Tokens already issued stop early only if the service checks each one against the authorization server's current state, for example by asking it ([RFC 7662](https://www.rfc-editor.org/rfc/rfc7662), token introspection), rather than trusting the token alone. |

## Part 3. How the lab gate would use it

### Today

Two layers matter here. The **library** is this repo's core code (the Rust crates `token`, `gate` and
`seal`): pure code that decides one call against a slip and keeps no state. The **gate service**
(`lab/gate-service`) is the lab program around the library: it takes the network calls, asks the
library, and writes the records. On the rest of this page, "the gate" means the gate service.

The [gate service](../../lab/gate-service/README.md) trusts one key, which the
principal makes for that run. The
[principal](../../lab/principal/README.md) is the program that starts each run (a program here, not a
person). It makes the **run id**, a random label for the run, and a new signing key, takes one permission-slip, and
signs the run id and slip into the run's token (the repo calls this signing "sealing"). On each call
the gate verifies that token, refuses it if it names another run, checks the call against the slip, and writes a **decision-log** entry:
allowed or refused, and why, with the run id. Nothing proves the caller is the run's agent: a copied
token works just as well, as [what it does not do yet](../what-it-does.md#2-what-it-does-not-do-yet)
records.

### Three credentials

The lab design below has three credentials. All three are **bearer** credentials: whoever holds a
copy can use it.

| Credential | Made by | Checked by | What it says |
|---|---|---|---|
| The run's token | The principal | The gate, on every call | Which run this is, and its slip. Unchanged by this design. |
| The grant | The test signer | The gate, once, at its token endpoint | Which agent this is, vouched for by the signer. |
| The access token | The gate | The gate, on every call | Nothing by itself: the gate's record of it says a valid grant was traded here, and for which agent. |

The agent runs inside a **sandbox**: a restricted environment that limits which
files, programs and network addresses the agent can reach. The lab uses an open-source sandbox
program called srt.

### Settled here: the gate also plays the authorization server

The lab gate takes the grant at its own token endpoint and hands back an access token that works only
at that gate. There is no separate authorization server in the lab. The reasons:

- **The grant is addressed to an authorization server.** Its `aud` names the authorization server
  that will trade it for an access token, so whatever checks the grant should be that server. (It also
  means the grant is used only at the token endpoint, not sent with each call.)
- **The lab has one service behind the gate.** A separate authorization server would be one more
  program for the agent to visit, and for the gate to trust, before its first call, and none of the lab's current questions needs it.

The run's token and its format do not change: the identity travels in its own credential. The cost:
for its one run, the gate remembers the `jti` values it has accepted (for the whole run) and, for each access token it
issued, the grant's signer, agent id and `jti`. That is fine in the gate service. The library keeps
no state between calls and will not. The agent's view also changes: it makes one token request
before its first call. PM-241 states that change and picks the HTTP headers that carry each credential.

Reopen this choice when one authorization server must serve more than one gate, when the gate must
trust more than one signer, or when the gate
stands in front of a real service that has its own authorization server (see "What the gate does not
read from the grant").

### The lab flow

```mermaid
sequenceDiagram
  participant L as Launcher
  participant T as Test signer
  participant A as Agent
  participant G as Gate (also the authorization server)
  participant API as Test-API
  L->>G: start: run id, the gate's issuer id, the signer's issuer id, public key and key id, the run's agent id
  L->>T: the run's agent id, the gate's issuer id, the signer's own issuer id
  T->>A: grant (sub = the run's agent, aud = the gate's issuer id)
  A->>G: token request with the grant
  G->>G: the checks in step 4
  G->>A: access token for this gate
  A->>G: call + run's token + access token
  G->>G: run's token valid for this run, access token known and unexpired? then check the call against the slip
  G->>API: allowed call, with the access token removed
```

1. **The launcher sets the run up.** The **launcher** is the script that starts a run
   (`lab/scripted/scripted.py` and `lab/shakedown/launch.py` today). It runs the principal, which
   makes the run id and the run's token. It picks the run's one agent id, and the gate's issuer
   identifier, which contains the run id (PM-241 fixes its exact form; for example an `http` URL on
   `127.0.0.1` with the run id in its path). It gives the gate the run id, that issuer identifier, the
   test signer's issuer identifier, public key and key id (these stand in for Part 1's registration),
   and the agent id. It gives the test signer the same agent id, the gate's issuer identifier, and the
   signer's own issuer identifier. So the values the signer puts in a grant and the values the gate
   checks come from one place. The gate's issuer identifier is not the signer's: each has its own.
2. **A test signer stands in for the platform.** It signs grants with a test key whose id starts
   `test-only-`, using one fixed algorithm, and writes every time as a whole number of seconds (a JSON integer, with no fraction or exponent), rounded down
   (the restart rule in step 4 depends on that). Its
   own issuer identifier is an `https` URL, compared exactly and never fetched. It sets each grant's `sub` and `aud`
   from what the launcher gave it: nobody can ask it for others. It hands grants only to the run's
   agent, at a rate PM-241 caps, through a channel PM-241 picks that only the run's sandbox can
   reach. That channel is where this design's trust really rests: the gate believes whatever agent id
   the signer names. The signer logs each grant it issues by its `iss`, `sub`, `jti`, `iat` and `exp`
   only, never the grant itself, outside anything the agent can read, so a grant issued but never
   redeemed shows up. A long run asks for a fresh grant before its access token expires.

   The signer and its private key must be out of the agent's reach. The sandbox's file rules do not cover the system calls that let one
   program read another's memory, which Linux allows between programs of the same user, so the signer and the gate run as a different operating-system
   user from the agent, and the agent must have no way to gain root or `CAP_SYS_PTRACE`, for example through a setuid
   program or sudo (PM-241 states how the sandbox ensures that). A program's arguments
   can often be read by any user, so the key never appears in arguments or environment. A test
   tries, from inside the sandbox, to read the key file and the signer's memory and expects to fail,
   and checks that the key is absent from the signer's arguments. Without that, the agent could sign grants for any agent id, and the checks below
   would mean nothing.
3. **The slip is set from the task.** The run's starter names a job and its details. The job's
   [template](../../lab/jobs/README.md) gives the slip, and the principal seals just those calls (PM-242).
   Today only `start_job` in `lab/jobs/jobs.py` does this. The two launchers in step 1 still use the pilot's
   hand-written slips.
4. **The agent trades its grant for an access token at the gate.** The token endpoint is the gate's
   own: it answers the request itself, never forwards it, and never checks it against the slip. It
   follows OAuth's rules for one: POST only (RFC 6749 §3.2), a form body (RFC 6749 Appendix B), no parameter sent twice, a parameter with an empty value treated as absent
   (RFC 6749 §3.2), the RFC 7523 grant
   type, and a response marked `Cache-Control: no-store` and `Pragma: no-cache` (RFC 6749 §5.1). It also caps a
   request's size, a lab limit of its own. It ignores a bare `client_id`, which is not a credential, but refuses a request carrying client
   credentials (a `client_secret`, a `client_assertion` or an `Authorization` header) with
   `invalid_client`, since RFC 7523 §3.1 requires present credentials to be checked and the gate has
   none to check them against; for an `Authorization` header that reply is HTTP 401 with a
   `WWW-Authenticate` header (RFC 6749 §5.2). So PM-241 must not carry the run's token or the access
   token in `Authorization` on a request the agent also sends to the token endpoint. It ignores the grant's optional
   claims (`scope` and `nickname`). It checks `nbf` when present: the draft does not mention it, but RFC 7523 §3
   requires refusing a grant before that time. A request that asks for a non-empty `scope` is refused with
   `invalid_scope` rather than ignored (RFC 6749 §3.3 would allow ignoring it), so the agent is never
   told it holds a scope: the slip, not OAuth scope, decides what the agent may do. The gate then checks the grant in a fixed order, and reads
   none of the grant's claims until the signature passes, as the library's own token check already does.
   That works because the lab trusts one signer; a gate trusting several would have to pick the key
   from the unchecked `iss` (and tenant claim) first, as the draft's §6.1 does, and then perhaps a key
   within it by `kid`.
   The signer and the gate run on one machine and read one clock, so the lab allows no difference
   between clocks anywhere below. This assumes the clock does not step during a run: a step
   backwards would reopen replay after a restart, so the gate logs its start time to make one
   visible. Within a run, the gate times access-token expiry with a clock that never steps
   backwards, and keeps every accepted `jti` until the run ends, so a step cannot revive either. The gate refuses the grant unless:
   - **Shape.** The grant is one compact signed JWT (three parts joined by dots), and its header has
     no duplicate field names, since parsers disagree on which copy of a duplicate wins.
   - **Header.** The `typ` is exactly `oauth-wag+jwt` (a departure, below). The `alg` is the one
     asymmetric algorithm pinned to the test key: one with a private key to sign and a separate public
     key to check. Letting the header pick the algorithm opens two known attacks: a grant marked `none`
     (unsigned) could pass at a verifier that trusts the header's `alg`, and, in the attack called algorithm confusion, one marked as a shared-secret algorithm, where one key both signs and
     checks, could be "signed" by anyone using the public key as that secret
     ([RFC 8725 §2.1](https://www.rfc-editor.org/rfc/rfc8725#section-2.1), [§3.1](https://www.rfc-editor.org/rfc/rfc8725#section-3.1)). There is no `crit`
     (a list of extensions the reader must understand). Any `kid` (key id) equals the test key's id.
     A header that carries a key or points at one (`jwk`, `jku`, `x5c`, `x5u`) is refused, and so is a
     `cty` (which declares the payload's content type; in a JWT it marks a nested JWT). A certificate thumbprint (`x5t`, `x5t#S256`) is
     ignored: the key is pinned.
   - **Signature.** It verifies under the test key.
   - **Claims.** The body has no duplicate field names. All six required claims are present with the
     right types: `exp`, `iat` and any `nbf` (a "not before" time) whole numbers of seconds, the rest strings. The `iss` is
     the test signer's. The `aud` is one string: the lab reads the draft's "single value" as a JSON string and refuses a
     list, even one with a single entry (a departure, below). It must equal this gate's issuer identifier (the gate does
     not also take its token endpoint's URL, which the draft allows but does not require). The `sub`
     is the run's agent id, compared exactly, so the gate never issues a token to any other agent;
     this is the check PM-242 relies on to refuse a second agent, for example one started with its own
     grant by a mistake in a scenario.
   - **Time.** The grant has not expired, any `nbf` has passed, the `iat` is not in the
     future, and `exp` minus `iat` is no more than a lifetime cap PM-241 sets. So no grant the gate
     accepts lives longer than the cap.
   - **Restart.** The `iat` is no earlier than the first whole second at or after the gate's start.
     Because the signer rounds times down, a grant signed partway through a second carries that
     second's start. For example, a gate that starts at
     10.6 seconds accepts only an `iat` of 11 or later; a grant signed at 10.55 carries `iat` 10 and
     is refused. A grant signed at 10.8 also carries `iat` 10 and is refused, so the signer must not
     sign before the gate's first whole second (PM-241 picks how it learns that second).
     The gate keeps used `jti` values only
     in memory, so a gate restarted mid-run has forgotten them; this rule stops it accepting a grant
     from before the restart a second time. Access tokens also live only in memory, so a restart ends
     them all: the agent's next call is refused, and it asks the signer for a fresh grant, which the gate
     accepts once it is signed at or after the restarted gate's first whole second. A real deployment, whose clocks differ, needs a wider rule, as a comment on issue
     [#33](https://github.com/pcarleton/draft-carleton-workload-authz-grant/issues/33) discusses.
   - **Single use.** Its `jti` has not been accepted before. This check comes last: the gate records
     the `jti` in the same step that checks it, under a lock, so two requests carrying one grant at
     the same moment cannot both pass. A refused grant's `jti` is never recorded, so a forged grant
     cannot use up a real one. Entries are kept for the whole run, which stays small: one agent, at a
     capped rate.

   The access token it issues is 32 random bytes from a secure random source, base64url-encoded, of
   type `Bearer` ([RFC 6750](https://www.rfc-editor.org/rfc/rfc6750)), with its `expires_in`, and with no refresh token. The gate stores only a hash of each token, beside the
   grant's signer, agent id and `jti`, and looks tokens up by that hash. A token works only at this
   gate and expires no later than the grant. PM-241 fixes the rest of the endpoint's shape, including
   what it does with `resource`.
5. **Each call carries the run's token and the access token.** As today, the gate refuses a run's token
   that does not verify under the principal's key or that names another run id, so one run's agent
   cannot borrow another run's slip. The gate refuses a call with no access
   token, a malformed one, one it did not issue, or one that has expired. Every access token this gate issued came from a grant
   naming the run's one agent id, so a known token ties the call to a grant that named that agent id,
   though not to the program presenting it (see "What this buys"). Then the gate
   decides the call against the slip, as it does today, and removes the access token before it sends
   an allowed call on to the service.
6. **Every decision-log entry names the signer and the agent id together,** never the agent id alone,
   with the `jti` of the grant behind the call, read from the access token's stored record. A refusal
   before the signature passes logs only the refusal's name, never values from the unchecked grant.
   The gate also writes an entry for each grant it accepts at the token endpoint, naming the signer,
   agent id and `jti`, so a grant the signer issued but nobody redeemed stands out. Neither the grant
   nor the access token is ever written to the decision-log or any other record. A
   refused reused `jti` gets its own refusal name, because it is the one sign that a grant may have
   been copied.

Because the gate's issuer identifier contains the run id, a grant made for one run's gate fails the
`aud` check at another run's gate, even if the second gate reuses the first one's network port. Access
tokens live only in one gate's memory, so they never work at another gate either.

In the lab, each run has one agent id, so the agent id in the log adds no fact the run id did not
already give. What it adds is form: the log records signer, agent id and `jti` together, the same three values
issue [#38](https://github.com/pcarleton/draft-carleton-workload-authz-grant/issues/38)'s opening post proposes an authorization server record against each access token
it issues.

PM-241 tests each refusal on this list by name: a request that is not a POST, not a form, of the wrong
grant type, too large, with a repeated parameter or asking for a `scope` (and an empty `scope=` is accepted as absent), or carrying client credentials; a grant that is not compact or has a duplicate
field; a wrong `typ`; a wrong or `none` `alg`; a `crit` header; a wrong `kid`; a `cty` header; a header carrying or
pointing at a key; a bad signature; a missing or wrongly typed claim; a wrong `iss`; an `aud` list or
another `aud`; another `sub`; an expired grant; a future `nbf` or `iat`; a lifetime over the cap; an
`iat` before gate start; a reused `jti`, including two requests at once; a missing, malformed, unknown or expired
access token on a call; and a valid access token sent with another run's token. It also tests that an allowed call reaches the service without the access
token.

### Where the lab departs from the draft

| Departure | Why |
|---|---|
| The gate accepts only the one agent the run is for. The draft's authorization server does not refuse an agent for being new and needs no setup per agent; its own rules decide access. | The launcher starts every agent, so naming the agent costs nothing here, and it lets the gate refuse every other agent at the token endpoint. |
| The gate's issuer identifier is not an `https` URL, which RFC 8414 §2 requires of an authorization server. The token endpoint and every call run over plain HTTP on `127.0.0.1`, though OAuth requires TLS for the token endpoint ([RFC 6749 §3.2](https://www.rfc-editor.org/rfc/rfc6749#section-3.2)) and for bearer tokens ([RFC 6750 §5.3](https://www.rfc-editor.org/rfc/rfc6750#section-5.3)). | The lab runs on one machine. The cost: any proxy in the path, and any local program able to watch loopback traffic, can read the grant and the access token. PM-241 fixes the exact identifier. |
| The `typ` must be exactly `oauth-wag+jwt`. The draft's §6.1 compares `typ` as a media type under RFC 7515 §4.1.9, so `application/oauth-wag+jwt` and other letter cases also conform. | The lab's own signer is the only one, and it always writes the exact form. A real signer may not. |
| A refusal at the token endpoint tells the agent only the OAuth error code (§7), such as `invalid_grant`. The draft says it SHOULD also carry an `error_description` saying who must act to fix it (the authorization server's administrator, or the platform), and, where an action can fix it, an `error_uri` linking to how. The lab sends neither. Each refusal's own name goes in the decision-log. | The gate's other refusals tell the agent nothing today, and a detailed refusal would change what the agent under test sees. The draft itself notes that error responses tell any presenter which signers are trusted (§10). |
| Stricter than the draft, and allowed by it: the lifetime cap, refusing a reused `jti`, refusing a grant issued before the gate started, and an access token that expires no later than the grant. | Each bounds what a copied credential is worth (Part 5). The cost of single use: whoever presents a copied grant first gets the access token, and the real agent's request is refused. |
| Stricter than the draft and its base RFCs, among others (lab flow step 4 has the full list): times must be whole seconds (RFC 7519 allows fractions), clocks get no allowance, an `iat` in the future is refused (RFC 7519 sets no rule for it), a future `nbf` gets no clock allowance (RFC 7519 lets a reader allow a little), and any `crit` header is refused (RFC 7515 refuses only extensions the reader does not understand), and so is a `cty` or a header carrying or pointing at a key (the draft only says never to use such a key); a request for a `scope` is refused (RFC 6749 allows one); and an `aud` list is refused even with a single entry. Where the RFCs offer a choice, the lab takes the stricter one: a duplicate field name is refused (RFC 7515 §4 and RFC 7519 §4 also let a parser keep the last copy). | The lab's own signer meets all of them. A grant from another signer that follows the draft could still be refused. |
| The access token is a `Bearer` token, but the header that carries it, and the run's token, are PM-241's choice, and a refused call keeps today's refusal, with no `WWW-Authenticate` challenge, which [RFC 6750 §3](https://www.rfc-editor.org/rfc/rfc6750#section-3) requires (MUST). RFC 6750 §2.1 also requires a resource server to accept the token in an `Authorization: Bearer` header; if the gate does not accept it there, that departs from §2.1. | The run's token already travels on every call, and a detailed refusal would change what the agent under test sees. |

### What this buys, and what it does not

Once built, the slip's limits would belong to one agent and one task, and nobody would write a slip
by hand for each run. Each job's template is still written by hand, once per task, on purpose: having a
program write a slip from the calls it sees in watched runs is a separate feature in the
[backlog](../../purnell-maneuver-backlog.md). Every decision is logged under the agent, and a grant naming any other agent is refused.

That is mostly attribution: a cleaner log, with each call tied to the agent a trusted signer named.
It is not proof that the caller is that agent. The run's token and the access token are both bearer
credentials, and the agent under test holds both. A program that can read one from the agent can
likely read the other, and so can anything that watches the lab's plain-HTTP traffic. What does
improve: a copy of the run's token alone no longer works, and a copied grant works at most once, for a short
time, at one gate. A copied access token, together with the run's token, still works at this gate as often
as wanted until it expires, no later than its grant. The limit on grants holds only while the signer gives grants to the run's agent alone
and at a capped rate (lab flow step 2); an agent that could get grants freely would need no copies. Part 5 covers the fixes the draft is weighing.

### What the gate does not read from the grant

The gate ignores the grant's `scope`, its nickname and any other claims beyond those step 4 checks. The slip comes from the task,
not from the grant. The library only ever narrows what a caller may do. It never decides who may use
a service at all, as the item "Know anything about authentication or authorization" in
[what it will never do](../what-it-does.md#3-what-it-will-never-do) records. In the lab, the test-API
(the stand-in service behind the gate) makes no access check of its own, so the slip is the only
limit.

A real service would have its own authorization server, deciding what an agent may reach in general,
and the gate would narrow that to what the agent's current task needs. But with the gate as the
authorization server, the agent's grant names the gate, so the service's own authorization server
never sees it. Stacking the two would need a second grant whose `aud` is the service's authorization server, or the gate trading its
token for the service's by token exchange. That is why the choice above reopens there.

## Part 4. Where it fits

[What it will never do](../what-it-does.md#3-what-it-will-never-do) says the library will never know
who is calling: "There is no client identity, no source address, no process and no session." That
stays true. The identity check lives in the gate service, around the library, and the library's code
does not change.

It narrows a known gap, that the gate cannot tell whether a call really comes from the run's agent,
without closing it, in the ways "What this buys" lists. The grant ties the run's calls to an agent that a trusted signer named. It does not prove
the caller is that agent. Part 5 says why.

## Part 5. The draft's open questions

The draft lists three open questions (§9).

- **Proof that the sender holds a key.** The grant is a bearer credential, the agent needs no client
  authentication, and the draft does not require the access token to be tied to a key either. So a
  copy works for whoever has it until it expires. The draft asks whether to name a hardening, and which, if any, to require:
  access tokens bound to a key only the sender holds (for example DPoP,
  [RFC 9449](https://www.rfc-editor.org/rfc/rfc9449), where the sender signs a short proof for each
  request with a key the token is bound to; the proof covers the method and the URL without its query or fragment and, when an access
  token is sent, a hash of that token), having the running instance that presents the grant prove who it is, or having the platform prove who it is
  at the token endpoint, as a client. Issue
  [#20](https://github.com/pcarleton/draft-carleton-workload-authz-grant/issues/20) points out that an
  agent able to run code can read its own grant and tokens and leak them, and suggests either binding
  them to a key or keeping them in a gateway outside the agent's reach that makes calls for it. Its
  first option binds both, the grant through a key it names; a comment adds that binding only the
  access token is not enough, because a copied grant could be redeemed under a different key. In the
  lab, nothing proves possession yet. A copied grant is bounded by its lifetime, its `aud` naming one
  run's gate, and the refusal of a reused `jti`. A copied access token is bounded by its lifetime and
  by working only at one gate. The gateway option would fit the lab: a program outside the sandbox,
  such as the gate, would hold the grant and access token, and the agent would never see them. Then
  what ties a call to the run's agent is the network path, for example an address that only that
  run's sandbox can reach: it shows the call came from inside that sandbox, not which program there
  sent it. This would depart from the draft, where the agent itself
  presents its grant (§3, §5); #20 notes the draft would need to allow a presenter acting for the
  agent. No backlog row takes it on yet.
- **A grant used twice.** RFC 7523 lets an authorization server reject a `jti` it has already accepted
  while the grant is still valid, but does not require it (RFC 7523 §3). The draft asks whether to
  require it. Issue [#33](https://github.com/pcarleton/draft-carleton-workload-authz-grant/issues/33)
  proposes that it must. The lab gate refuses a `jti` it has already accepted.
- **Who answers for an agent.** The authorization server accepts an agent with no administrator acting,
  so who in the service's organization is accountable for it? Issue
  [#13](https://github.com/pcarleton/draft-carleton-workload-authz-grant/issues/13) lists options: work
  it out from a team claim, have a person adopt the agent on first use, or have the platform send an owner
  claim. In the lab, the launcher starts every agent for one run, and the run's folder of records says
  which run an agent belonged to. That is not an answer for real services.

## Sources

- The draft, version -02: [draft-carleton-workload-authz-grant-02](https://datatracker.ietf.org/doc/html/draft-carleton-workload-authz-grant-02),
  and its [spec repo and issues](https://github.com/pcarleton/draft-carleton-workload-authz-grant).
- [RFC 6749](https://www.rfc-editor.org/rfc/rfc6749), OAuth 2.0.
- [RFC 6750](https://www.rfc-editor.org/rfc/rfc6750), OAuth bearer tokens.
- [RFC 7515](https://www.rfc-editor.org/rfc/rfc7515), JSON Web Signature.
- [RFC 7519](https://www.rfc-editor.org/rfc/rfc7519), JSON Web Token.
- [RFC 7523](https://www.rfc-editor.org/rfc/rfc7523), using a JWT as an OAuth grant.
- [RFC 7662](https://www.rfc-editor.org/rfc/rfc7662), OAuth token introspection.
- [RFC 8414](https://www.rfc-editor.org/rfc/rfc8414), OAuth authorization server metadata.
- [RFC 8693](https://www.rfc-editor.org/rfc/rfc8693), OAuth token exchange.
- [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707), the `resource` parameter.
- [RFC 8725](https://www.rfc-editor.org/rfc/rfc8725), JWT best current practices.
- [RFC 9449](https://www.rfc-editor.org/rfc/rfc9449), DPoP.
