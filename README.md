


# AusPlay

React (Vite) frontend + FastAPI backend. The current MVP foundation includes account
registration and login, an adult-age confirmation, a game catalogue, and a practice-room
lobby where signed-in users can create rooms, join other players, and play server-validated
Draughts, Chess, Ludo, Whot, and Golf, plus scorecard simulations for Polo or Snooker.
Each signed-in player can view a private profile with completed match
history, per-game results, win rate, and solo Draughts progress. Signed-in users can also
play all seven games against the computer. Chess, Ludo, Whot, Golf, Polo, and Snooker each
have independent 100-level progression saved to the account; wins unlock the next level.
All seven solo games offer Easy, Medium, and Hard settings, separate from level progression;
difficulty is retained when resuming a game.
Computer opponents make server-side moves in the board and card games and take server-resolved
Golf shots, while Polo and Snooker generate difficulty- and level-based scorecards. Draughts retains its existing
solo mode.
Chess supports standard legal moves, checkmate, castling, en passant, and promotion. Golf is
a nine-hole, par-36 course for 2-4 players or solo play against the computer. Players aim by
dragging on the course, choose a driver, 7 iron, wedge, or putter, and set shot power. The
server simulates flight, bounce, terrain, water and out-of-bounds hazards. Hazards add one
penalty stroke and replay from the previous lie; players pick up at 15 strokes on a hole.
Golfers take turns until each holes out; the lowest total wins. Polo is a two-player,
four-chukka scorecard match; each
player represents a team and enters goals in turn. Snooker is a two-player,
best-of-three frame scorecard; players enter their frame points in turn, and the first to
two frame wins takes the match. Polo and Snooker scorecard results are self-reported for friendly
practice.

Football is listed once in the catalogue; choose whether to play its local computer match or
create/join a free online room. The local mode is an 11-a-side match against the computer with two 45-minute halves
on an accelerated six-minute match clock, a halftime ends switch, goals, goalkeeper saves, and a
full-time result. The match includes throw-ins, corner and goal kicks, free kicks for offside or
fouls from behind, penalty kicks for fouls in the penalty area, advantage play, yellow cards, red
cards after a second yellow, up to five halftime substitutions, and balanced/attacking/defensive
tactics. The computer uses support runs and pressure-aware passing. Control one player, pass,
shoot, tackle, and switch players. In a supported
desktop browser, connect a PS4/PlayStation pad by a data-capable USB cable or Bluetooth: left
stick moves, Cross passes, Circle shoots, Square tackles, Triangle switches player, the right
stick aims shots, and L1 plays a through pass. Keyboard controls are also available.
Online Football rooms are free 1v1 matches where each player controls a full 11-player side.
The server validates team ownership and input ranges, calculates movement and match state, and
records the result; browser-submitted player positions and scores are never trusted. Online matches
include offside, throw-ins, corner and goal kicks, free kicks, penalties, advantage, yellow and red
cards, up to five halftime substitutions per team, and balanced/attacking/defensive tactics, as well
as goals, halves, and full time. Online Football has no wagers or payouts.

For production deployment, follow [DEPLOYMENT.md](./DEPLOYMENT.md).

The first game uses forward-moving men that may capture backwards, flying kings, mandatory
captures, and continuation of multiple jumps with the same piece. Ludo supports 2-4 players,
four tokens per player, six to leave base and earn another roll, safe squares, blockades,
captures, and exact rolls
to finish. Captures do not earn another roll and there is no three-sixes penalty. Ludo dice use
a committed server seed and a client seed generated for each roll; the server seed is revealed
after the match, and the UI can verify the commitment and recorded rolls. Each client seed is
32 cryptographically random bytes; the nonce is the game version before the roll. The game
derives a big-endian HMAC-SHA256 value from `client_seed:nonce:attempt`, rejection-samples it
without modulo bias, and maps the accepted value to 1-6.
Chess uses standard chess rules; the server validates every move and records the match.
Golf uses a fixed nine-hole course (par 36), with server-enforced turn order, shot physics,
terrain, hazards and stroke limits. The lowest total wins.
Polo uses four chukkas, with team goals entered by players in turn; ties are supported and
scores are not independently verified.
Snooker uses a best-of-three frame scorecard; players enter break points for each frame,
and the first to two frame wins takes the match. Frame and match ties are supported.
Polo and Snooker scorecard results are not independently verified.
Whot uses a 54-card deck and deals five cards. Circle and Triangle have 1, 2, 3, 4,
5, 7, 8, 10, 11, 12, 13, and 14; Cross and Square have 1, 2, 3, 5, 7, 10, 11, 13,
and 14; Star has 1, 2, 3, 4, 5, 7, and 8. The deck also has five Whot 20 wild cards.
Cards match by suit or number. A 1 holds
the next player, a 2 or 5 makes the next player draw two or three and skip, an 8 skips the next
player, a 14 makes each opponent draw
one while the player keeps their turn, and WHOT 20 chooses the next suit. Penalty cards do not
stack; when unable to play, a player draws one card and their turn ends. Selecting a playable
game card preselects it in room creation and filters the room list. Game updates are sent as
version-only WebSocket notifications; each player fetches their own private snapshot, with
polling retained while reconnecting. Practice rooms can be free or use an optional equal
per-player NGN stake selected by the room creator. The stake is displayed before joining and
escrowed only when the room fills and its game starts. A sole winner receives the pot less 10%
of losing stakes; a tie refunds each player's stake. Financial matches settle immediately when
the game engine records a result. A later dispute does not reverse a completed payment.
Multiplayer Whot rooms use the standard rules by default and start when a second player joins.
The owner can change whether 2 keeps its Pick 2 effect, whether 5 keeps its Pick 3 effect, and
whether the five Whot 20 cards are included. Any change to those defaults requires unanimous
agreement from the seated players before the match starts; disabling a pick effect makes that
card a normal number card. Agreed rules stay fixed for the match. Solo Whot keeps the standard
rules.
The room owner chooses the game for the next match; all seated players must approve a
rematch. A rematch keeps the room and stake, while each match settles independently.
Unanimously stopped matches refund the current round's locked stakes before the next
match begins. Players may leave at any time; ownership transfers to a remaining player,
or an empty room is closed. In a free active match, the owner can invite a replacement
who takes over the vacated seat and its current game progress. Active staked matches do
not allow replacements: a two-player departure forfeits to the opponent, while a
multiplayer match continues without the departing player. The owner may invite new
players after a match ends for the next rematch. Owners can remove rooms that are not
currently active; removal hides the room from listings while retaining match history and
settlement records.

The Virtual Games section offers timed prediction rounds. Players can select outcomes across
rounds, enter one stake, and submit an accumulator; the stake is moved from available to locked
wallet funds once. Combined odds multiply each selected outcome's decimal odds, and the potential
return is the stake multiplied by the combined odds. All selected outcomes must be correct for a
return. Accumulators settle only after every selected round has settled.

Odds are randomly generated for every outcome in 0.01 increments from 0.45 to 2.55 and remain
fixed for the life of each round. At least 10 completed matches are still required before a
historical round is eligible for wallet predictions; otherwise, rounds use generated outcomes.
Player labels are anonymous, and results are revealed after rounds close.
Generated rounds are simulations, not externally verified match results. Odds are not guaranteed
probabilities or financial advice, and the virtual feed must not be presented as a live external
sportsbook feed.
Some games use player-entered scorecards; those scores are not independently verified, so
completed-match history must not be presented as externally verified results.

Wallet balances are held in integer kobo. New accounts start at NGN 0; there is no automatic
NGN 5,000 grant. Players can fund wallets through Paystack checkout, and only an administrator
can issue manual top-ups after verifying the funding outside the application. Top-ups are recorded
with an audit reference and reason. Paystack deposits are credited only after server-side
transaction verification or a signed webhook, with the amount and currency checked against the
pending deposit. The Paystack secret must be configured on the backend, and the Paystack webhook
must point to `/payments/paystack/webhook`. Keep deposits and withdrawals disabled until the
Paystack account, webhook, and supported jurisdiction are configured and verified.

For testing only, the wallet funding script supports `--test-mode`. Local databases require
`AUSPLAY_ENV=test` (or `development`) and SQLite or PostgreSQL at `localhost`, `127.0.0.1`, or
`::1`. A remote staging PostgreSQL database additionally requires `AUSPLAY_ENV=staging`, the
`--allow-remote-staging-test-credits` flag, and `AUSPLAY_TEST_DATABASE_HOST` set to the exact
database hostname. It records explicitly labeled test credits without payment references. Create
the administrator and test player accounts in that database first. Never enable this mode on
production.

```powershell
$env:AUSPLAY_ENV = "test"
Set-Location C:\Users\HP\Desktop\ausplay\backend
python -m app.fund_verified_wallets --admin adminappcom --test-mode --test-run-id wallet-test-01
python -m app.fund_verified_wallets --admin adminappcom --test-mode --test-run-id wallet-test-01 --apply

```

The first command is a dry run. The second applies test credits to the configured isolated test
database. Use a new test-run ID for each separate test credit. Never use test mode against production.

For a remote staging database, set `AUSPLAY_ENV=staging` and
`AUSPLAY_TEST_DATABASE_HOST` to the hostname from its `DATABASE_URL` (without username,
password, or port), then add `--allow-remote-staging-test-credits` to both test-mode commands.

These features handle money and are not a substitute for legal, payment-provider, age, KYC,
consumer-protection, or responsible-play review. Do not launch them to users until the required
approvals, controls, and operational procedures are in place.

## Host and moderation workflow
Players can request Host access; an administrator must approve the request before the user can
propose published rulebook text. Approved text changes the public rules description only—the
game engines continue to enforce their built-in rules. Signed-in users can report a room or
player, and administrators can resolve or dismiss reports with a note. Report review does not
automatically suspend accounts or change match outcomes.

To bootstrap an administrator, first create and verify the account, then run
`alembic upgrade head` followed by `python -m app.admin_cli USERNAME` from the `backend`
directory. The command promotes an existing account in whichever database is configured through
`DATABASE_URL`. For a hosted frontend, run it from the deployed backend service's shell so it
targets the same production database used by the live API; running it locally without the
production `DATABASE_URL` only promotes the local account. Sign in to the hosted app with that
account and refresh the page after promotion. The frontend shows Administration only when the
live API returns the `admin` role; there is no public endpoint for granting administrator access.

The admin workspace includes a searchable, paginated user directory with profile and wallet
details. Each row shows the player’s completed matches, wins, losses, and win rate. Administrators
can filter the directory by game and win-rate range; selecting a player shows detailed per-game
results. Administrators can edit display names and recovery emails,
change player/admin roles, and deactivate or reactivate accounts. Deactivation revokes access but
retains wallet, payment, match, and audit records; Host access continues to be managed through
application review. The
Reports & disputes section provides review queues for moderation reports and game disputes, with
resolution or dismissal actions and required outcome notes.

Visitors can play solo against the computer without creating an account. Guest solo sessions use
short-lived server-issued access tokens, do not save account progress, and are cleaned up after
14 days. The admin Site analytics tab reports unique browsers, page loads, visitors today, and
recently active game browsers. Visitor identifiers are random first-party browser IDs; the server
stores only their hashes and does not associate visitor analytics with account details or IP
addresses. Counts are approximate and begin when the analytics migration is deployed.

Signed-in players can choose visible-tab break reminders (30, 60, 90, or 120 minutes, or off).
These reminders are optional and are not a hard play-time limit. Players can dispute a finished
game; administrators review disputes against its recorded result version and add an outcome note.
No identity documents or KYC information are collected. Choose an approved provider and launch
jurisdictions before making financial features available.

## Run the backend
The backend reads `DATABASE_URL` from the project-root `.env` file. Copy `.env.example`
to `.env` and set your database URL; if it is not set, the backend uses the local SQLite
database.

```
cd backend
python -m venv .venv
.venv\Scripts\activate        # Windows   (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
set SECRET_KEY=change-me      # Mac/Linux: export SECRET_KEY=change-me
set PAYSTACK_SECRET_KEY=      # Configure only on the backend when withdrawals are enabled
alembic upgrade head
uvicorn app.main:app --reload
```
API docs: http://localhost:8000/docs

## Run the frontend
```
cd frontend
npm install
npm run dev
```
Open http://localhost:5173

Database schema changes are managed with Alembic. See [DEPLOYMENT.md](./DEPLOYMENT.md)
for initial setup, existing-database adoption, and the migration workflow.




python -m app.fund_verified_wallets --admin adminappcom --reference-ekenehanson1212 "REAL_REFERENCE_1" --reference-timothy "REAL_REFERENCE_2" --reason "Verified cleared payments"

Set-Location C:\Users\HP\Desktop\ausplay\backend
alembic upgrade head
python -m app.admin_cli adminappcom