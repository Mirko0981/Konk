# PRO KONKURS BOT — beta

Telegram konkurs bot built with Python, Aiogram 3, MongoDB and a Render Web Service webhook.

## Included in this beta
- Premium-style reply-keyboard main menu and private profile summary.
- Multiple simultaneous active contests; each active contest has its own rating.
- Contest setup wizard: title, description, post channel, prize, winner count.
- Contest join and required-channel membership checks.
- Private channel join-request auto-approval for channels configured in MongoDB (bot must be administrator with invite/join-request rights).
- Participant post submission (text and media) and moderator approval/rejection.
- Approved posts are copied into the contest channel.
- Channel reaction-count updates are tracked; paid Telegram reactions are separately counted as Stars reactions.
- Configurable points per ordinary reaction and paid reaction (defaults are 1 each).
- Referral deep links; referral is credited after invitee joins a contest.
- Admin-created tasks with manual moderator approval.
- Admin score adjustments, winner archive, admin/moderator roles, statistics and broadcast.
- MongoDB persistence and Render health endpoint.

## Important limitations before public launch
- Stars tracking here means paid **channel reactions** exposed by Telegram's reaction-count updates. It does not collect Stars payments or provide a paid-entry feature.
- Telegram channel reaction counts are aggregate/anonymous; the bot cannot identify who reacted, only the post's total counts.
- Scheduled/repeating post campaigns, CSV export, fully automated channel-task verification, CAPTCHA/anti-fraud scoring, and robust contest end-time scheduler are not implemented in this beta.
- Moderator review UI is shared with the post-review queue; role-specific granular permissions need additional hardening.
- Contest post channel must be a channel where the bot is an administrator and can publish messages. Add the bot as admin before creating a contest.
- Configure required channels through the admin channel flow. The bot must be admin in private channels to approve join requests.
- Before launch, test with a private test channel and test users. Never use real paid Stars until all platform rules and accounting are reviewed.

## Setup
1. Create a Telegram bot with BotFather.
2. Create MongoDB Atlas database and allow network access for Render (for a quick test, allow `0.0.0.0/0`; use strong DB credentials).
3. Push the contents of this folder to a GitHub repository (do not upload `.env`).
4. Render → New + → Web Service → connect the repository → Free plan → Docker runtime.
5. Set environment variables:
   - `BOT_TOKEN` — Telegram bot token
   - `MONGO_URI` — MongoDB connection string
   - `DB_NAME` — `pro_konkurs`
   - `ADMIN_IDS` — comma-separated root admin Telegram IDs
   - `WEBHOOK_BASE` — public Render URL, e.g. `https://your-service.onrender.com`
6. Deploy and open `/health`.

## Admin workflow
- Open the bot and send `/admin` (root ID must be in `ADMIN_IDS`).
- Create contest and enter a numeric channel ID such as `-100...`.
- Add the bot as an administrator in the contest channel.
- Add required channels from **📢 Kanallar** using: `chat_id | title | public_url | contest_id`.
  Use `all` as contest_id for a channel required by all contests. The bot attempts to create a private join-request invite link; if that fails, the provided URL is retained.
- Add tasks from **🎯 Vazifalar** using: `contest_id | title | points | url | description`.
- Review posts and task submissions from **📝 Postlarni tekshirish**.
- Use **⭐ Ball boshqaruvi** to add or subtract points for a participant in a selected active contest.

## Render note
Render Free Web Services may spin down after inactivity. The first webhook request after sleep may be delayed while the service wakes up. This is a hosting-plan limitation, not a bot setting.
