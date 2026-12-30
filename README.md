# OpenTour

Open-source server for Mario Kart Tour 4.0.0, frozen on the last official season.

You need your own copy of the game, a domain, and a Linux server with nginx and Python 3.11.

## Setup

1. Get `OpenTourPatcher.exe` from the [releases](https://github.com/TheBlizZar/OpenTour/releases) (Windows). Its Keys tab makes `keys.json` and `mkt_4.0.0.zdict` from your APK, put them in `keys/`.
2. Set up nginx, see `deploy/`.
3. Install:

```
pip install -r requirements.txt
cp .env.example .env
python tools/fetch_resources.py --minimal
python tools/season_title.py
```

4. Put your domains in `.env`, then start the three services:

```
python server/run.py
python server/tools/izumo_listen.py --udp-port 11401
python server/natcheck.py
```

5. In the Patcher tab, make the APK or IPA for your server. Keep `opentour.keystore` for updates, and sign the IPA with AltStore, SideStore or Sideloadly.

> [!WARNING]
> Your domain needs a real certificate, like Let's Encrypt. The game refuses a self-signed one (error 806-2728).
> The patched game doesn't check the certificate for its game traffic, so avoid networks you don't trust.

## Panel

Set `OPENTOUR_PANEL_PASSWORD` in `.env` (12 characters or more), then open `/panel/` on your server.

"Publish every day" changes the shop, challenges and events daily. Without the panel, run `python tools/rotate.py` every day at 06:01 UTC.

Players sign in with a username and a password. For a forgotten password, or a username made before passwords existed, open the player in the panel and use "Set password".

## Extras

- Ghosts: unzip `ghost_pool.zip` from the releases in `server/data/`.
- Mii QR codes: `/baas/mii` on your server.
- The official CDN still serves most files. Run `fetch_resources.py` without `--minimal` to keep a full copy.

## Credits

- Ghosts provided by Apex
- Fonts: [Hanken Grotesk](https://fonts.google.com/specimen/Hanken+Grotesk), [Unbounded](https://fonts.google.com/specimen/Unbounded) (SIL OFL)

## License

GPL-3.0. Nintendo's files aren't covered: `Setting.bin`, `PlayerSkillParameter.bin` and the pipe contents are official server responses.
