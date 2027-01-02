# Proof Plus — Home Assistant Integration

Custom integration for [Proof](https://2proof.co.il) 4G dashcams (IME/EDOG devices). It signs in
to the Proof cloud with the same account as the mobile app and exposes your dashcam's live
position and telemetry in Home Assistant.

Unlike the original YAML-based integration, this one uses the current **v5 cloud API**
(`app-p106.2proof.co.il`) and is fully configured from the UI (config flow, re-auth and options).

## ☕ Support

If you found this project helpful, you can [buy me a coffee](https://coff.ee/niruse)!

## 🚨 Disclaimer

> This is an unofficial integration. You are responsible for the use of your credentials and your
> data. The author and contributors take no responsibility for any issues, account restrictions or
> data loss. Use at your own risk.


## Features

Per dashcam on your account:

| Entity | Description |
|---|---|
| Dashboard card **Car Trips** | Trips, speed, speeding and the route on a map. Comes with the integration and loads by itself (see [The trips card](#the-trips-card)) |
| `device_tracker` | Live GPS position (works with the map card and zones) |
| `binary_sensor` Online | Device connected to the cloud |
| `binary_sensor` Ignition | ACC / ignition state |
| `sensor` Speed | Current GPS speed (km/h) |
| `sensor` Total distance | Cumulative odometer reported by the device (km). A report a little lower than the last one is not shown, so the total never steps back |
| `sensor` Last trip | When the last trip ended; the trip itself is in the attributes (see [Trips](#trips)) |
| `sensor` Last trip top speed | Top speed of that trip (km/h) |
| `sensor` Driven today / Driven this week | Distance, with the number of trips, time, top speed, speeding and the list of trips as attributes |
| `sensor` Altitude / Heading | Last GPS fix details |
| `sensor` Device temperature | Internal device temperature (°C) |
| `sensor` GSM signal | Cellular signal strength (dBm) |
| `sensor` Last seen | Timestamp of the last report |
| `sensor` Last GPS fix | When the dashcam last had a satellite fix. Much older than *Last seen* means it has lost GPS and keeps reporting its last position — *GPS fix* then reads off |
| `sensor` Last message | The newest alert the cloud pushed, with the recent ones as attributes |
| `image` Front/Rear snapshot | A still from each camera, taken on demand (with live view enabled) |
| `image` Alert photo 1…N | The pictures the dashcam saved for recent alerts |

Redacted diagnostics are available from the integration page for troubleshooting. With **Debug
logs** on (see [Troubleshooting](#troubleshooting)) they also carry the integration's newest log
lines. The download names neither the dashcam nor the house: each device id reads `device_1`,
`device_2`, … and Home Assistant's address reads `<home-assistant-ip>`.

### Optional video features (off by default)

Enable these under the integration's **Configure** options — nothing activates or streams
unless you turn it on:

- **Event snapshots** — adds an `image` entity per dashcam showing the most recent impact/event
  snapshot, with the event's GPS location. The image is only downloaded when Home Assistant
  renders it.
- **Media browser** — lists the recordings under **Media → Proof Plus**: the whole **Cloud album**
  plus **Impact events** and **Collisions**, each split into **Videos** and **Images** and labelled
  by time and camera. Nothing is downloaded; a recording is fetched from the cloud only when you
  open it, and each folder lists the newest few (5 by default, configurable).
- **Live view** — see the note under [Live view](#live-view) below.
- **RTSP for an NVR** — see [RTSP for NVRs](#rtsp-for-nvrs) below.

## Installation

### HACS (recommended)

1. HACS → Integrations → ⋮ → **Custom repositories**
2. Add `https://github.com/niruse/Proof-Plus-Dashcam` as an **Integration**
3. Install **Proof Plus** and restart Home Assistant

The [trips card](#the-trips-card) is installed with it, also by the manual way below. There is no
dashboard resource to add and no separate card to download.

### Manual

Copy `custom_components/proof_plus` into your Home Assistant `config/custom_components/` folder and
restart Home Assistant.

## Configuration

1. Settings → Devices & Services → **Add Integration** → search for **Proof Plus**
2. Enter the **phone number** and password you use in the Proof mobile app
   (email addresses are not accepted by the Proof login service)
3. Enter the verification code that is sent to that number by SMS
4. All dashcams on the account are added automatically

The Proof cloud's sign-in lasts about a week. In its last day the integration tries to renew it;
if the cloud refuses — it has done so for some accounts — you get a notification and a
**Re-authenticate** prompt on the integration while everything still works. Press it and enter the
new SMS code (the password is remembered). The **Sign-in expires** diagnostic sensor shows when the
next one is due, and its `renewal_result` attribute shows whether the last renewal was accepted.

Re-authenticate rather than removing and re-adding the integration: a re-added entry starts with
the options at their defaults (live view, snapshots and the media browser off). It does pick up the
alert history, the last-read settings and the self-check result the removed entry left behind.

The polling interval (default 30 s — the same rate the device reports at) can be changed under
the integration's **Configure** options.

## Live view

Enable **Live view camera** in the options to add a live camera per dashcam. It is **off by default**
because the dashcam streams over its own cellular connection — so the session is opened only while
you are actually watching and is closed a few seconds after you stop.

The camera streams over **WebRTC** (this hardware does not support the RTMP path): the integration
opens the imclient WebSocket, sends an SDP offer to the device, exchanges ICE candidates and connects
through the Proof TURN relay, then bridges the media straight to the Home Assistant frontend as native WebRTC.
It works while the car is parked, **including audio** — the device's H.264 video and Opus audio are
forwarded to the browser untouched (no transcoding). Requires the `aiortc` package (installed
automatically).

Dashcams with a second camera get **Front camera** and **Rear camera** entities. The device can only
stream one camera at a time over a single session, so both entities share one connection and the
integration switches the device between them; opening the rear camera therefore changes what the
front camera shows until you switch back.

The **keep-alive** option controls how long the stream stays up after you stop watching (0 keeps it
running until closed, which uses cellular data continuously).

### Snapshots

A live card would be blank until you open it, because the dashcam only streams while it is being
watched. So with live view **and** event snapshots enabled, each camera also gets a **snapshot**
image: a still taken the first time it is asked for and then kept. The camera entity serves that
still too, which is what makes a picture card work — it shows the photo straight away and starts
the stream only when you tap it, instead of waking the dashcam every time the card is drawn. Nothing refreshes on a timer by default — every capture wakes the
dashcam and spends its mobile data — so a **Refresh snapshots** button takes a new pair when you
want one.

If you would rather they keep themselves current, the **Auto refresh snapshots** switch does that
on a timer, every 15 minutes by default (change it under **Configure**). It is off to begin with and
remembers what you chose across restarts, so it never quietly starts spending mobile data on its
own. The switch's `interval_minutes` attribute shows the rate in use.

## RTSP for NVRs

The dashcam can be recorded by an NVR (HiLook/Hikvision, Frigate, Blue Iris, Synology Surveillance
Station…) as an ordinary RTSP camera. Choose the mode when you add the integration, or later under
**Configure → RTSP / NVR** or with the **RTSP stream** control on the dashcam's device page:

| Mode | What the NVR gets |
|---|---|
| **Off** (default) | No RTSP server. |
| **Only when triggered** | Live video while a trigger is active, and a still **standby picture** the rest of the time. |
| **Always** | Live video whenever the NVR is connected. |

Give the NVR `rtsp://<home-assistant-ip>:8564/proof_<device id>` for the front camera and
`…/proof_<device id>_rear` for the rear one — the exact addresses are on the **RTSP / NVR** options
page and in the `url` / `rear_url` attributes of `binary_sensor.<device>_rtsp_live_video`.
Add a user name and password under the same page if the NVR should log in. Video only, H.264,
960×540 at about 20 fps — passed through exactly as the dashcam encodes it, nothing is re-encoded.

> **Set a user name and password.** The RTSP server listens on your whole network, because an
> NVR is another machine. Without a login, any device on the network can watch the cameras
> while they are live. Set both under **Configure → RTSP / NVR** and give the NVR the same
> ones. While RTSP is on without them, Home Assistant shows a notice under
> **Settings → System → Repairs** and the log has a warning.
>
> The login works with recorders that only answer a Digest challenge (Hikvision, HiLook) as
> well as with Basic ones (Frigate, ffmpeg, VLC): the integration asks for it itself, in
> front of its RTSP server. On a Hikvision / HiLook recorder add the camera with the
> *Custom* protocol, type the same user name and password, and choose TCP as the transfer
> protocol.

**Triggers** (only in *only when triggered*):

- **Alerts** — the alert types you pick (vibration/anti-theft, collision and SOS by default) start
  live video for 5 minutes; another alert in that time extends it. Alerts the cloud replays at login
  are ignored.
- **While driving** — from ignition on until ignition off, plus 2 minutes.
- **The `RTSP live` switch** — holds live video on until you switch it off.
- **The `proof_plus.rtsp_trigger` action** — live video for a number of minutes, from any
  automation; `proof_plus.rtsp_stop` ends every trigger at once.

`binary_sensor.<device>_rtsp_live_video` is on while live video is going out, and its attributes
show which triggers are active, until when, and whether an NVR is connected.

**The standby picture** is the last view from that camera, dimmed and labelled. It keeps the NVR
connected between triggers — no video-loss alarms, nothing to reconnect — and it never changes while
shown, so the jump to live video is what the NVR's motion detection records as the event. It costs
about 2 KB/s.

**Mobile data.** Live video runs over the dashcam's own mobile connection at roughly 750 kbit/s —
about 340 MB an hour. *Always* means that for as long as the NVR is connected, and it keeps the dashcam
awake while parked. go2rtc only pulls the stream while an RTSP client is connected, so with no NVR
connected nothing reaches the dashcam in either mode.

Good to know:

- **Both cameras.** The dashcam streams **one camera at a time** over **one session** — it ignores
  an offer for a second video track, or for its other address, and refuses a second session. So with
  *Cameras on the stream* set to **both** (the default for a two-camera dashcam), each camera gets its
  own address and NVR channel, and while live the dashcam switches between them every 15 seconds
  (configurable). Each channel shows live video on its turn and its last picture, marked *Paused*,
  in between; each switch costs about a second without video. Choose *front* or *rear* for one
  camera that is live all the time instead.
- The session is shared with the live-view cameras and the settings controls: a camera you open in
  Home Assistant keeps the dashcam for as long as you watch, and the Proof phone app cannot open live
  view while the stream is live.
- Live video starts about 10 seconds after a trigger — the time it takes to reach the dashcam over
  its mobile network — so the very start of an incident is in the dashcam's own event clip rather
  than in the NVR.
- The dashcam sends a keyframe only when asked, so the integration asks for one every two seconds
  while live; NVRs need them to start recordings and to recover from a lost packet.
- The RTSP server is a second instance of the go2rtc that ships with Home Assistant, on its own port
  (8564 by default); Home Assistant's own instance only listens on localhost.

## Example dashboard

`examples/dashboard.json` is a complete dashboard laid out like the mobile app, with five tabs.

To use it: create a new dashboard, open its ⋮ menu → **Raw configuration editor**, paste the file
in, and replace `YOUR_DEVICE` with your dashcam's id (the number in your entity names, e.g.
`camera.1234567_live_view` → `1234567`).

> The pictures below are rendered from `examples/dashboard.json` itself, with invented placeholder
> readings — no real location, plate or account data.

### Live

One card per camera: it shows a photo, and tapping it plays live video. The dashcam streams a
single camera at a time, so two live tiles side by side would both end up showing whichever one
won — one card each keeps it honest.

![Live tab](examples/images/dashboard-live.png)

### Location

Where the car is now, its recent track, the trip figures and the [trips card](#the-trips-card)
(added after this picture was taken).

![Location tab](examples/images/dashboard-location.png)

### Media

The latest event from each camera, a grid of recent snapshots to tap, and a way into the album.

![Media tab](examples/images/dashboard-media.png)

### Messages

The alert feed, newest first, with each alert's photos beneath it where there are any.

![Messages tab](examples/images/dashboard-messages.png)

### Settings

Every dashcam setting, the account's alert toggles, diagnostics and the self-check panel.

![Settings tab](examples/images/dashboard-settings.png)

## Messages

The app's **Messages** screen is not an API you can query — the cloud pushes each alert down a
WebSocket as it happens. The integration keeps that socket open and records what arrives in
`sensor.<device>_last_message`: the state is the newest alert's headline, and the recent ones
(up to 50) are kept in its `messages` attribute for the dashboard to list.

**The list starts empty and fills as alerts happen.** There is no history to fetch: the cloud only
queues alerts it has not delivered yet, releasing them in a burst at login and dropping them once
they are acknowledged. Everything older lives in a local database on the phone — clear the app's
storage and its Messages screen comes back empty too, so this is how the service works rather than
a limit of the integration.

Because that queue can still release a batch at login, each alert is stored under the id the cloud
assigns it, so a replay cannot duplicate the list.

Which alerts you get is controlled by the **Alerts** switches (ignition, vibration, collision,
share button, geofence, over-speed), the same account settings the app uses.

### Alert photos

Some alerts leave a picture from each camera in the cloud album — anti-theft, vibration and
collision do; ignition does not. The cloud gives no link between an alert and its pictures, so they
are matched the way the app's own screen appears to: by time, within two minutes either side.

Matched pictures become `image.<device>_alert_photo_1…N`, newest first, each carrying the alert it
belongs to (`alert`, `text`, `type`, `time`, `camera`, `message_id`) as attributes. `message_id` is
what lets the example dashboard put each picture directly under its own alert in the feed, the way
the app does. How many to keep is set by
**Alert photos to keep** under **Configure** — four by default, 0 to turn them off.

Every alert also fires a `proof_plus_message` event on the Home Assistant bus, so you can trigger
automations on one directly:

```yaml
trigger:
  - platform: event
    event_type: proof_plus_message
    event_data:
      type: coll
```

The socket carries no video and never wakes the dashcam — it is a link between Home Assistant and
the cloud. Because this is a push feed that can be quiet for hours, the sensor carries diagnostics
so a working-but-idle connection can be told from a broken one: `listening`, `connected_since`,
`session_id`, `frames_received`, `replies_received` and `alerts_received`. `replies_received`
counts answers from the server, so anything above zero means the socket is genuinely two-way.

## Trips

The positions Home Assistant polls cannot show a trip: during a drive the status the cloud hands
out may freeze. The cloud does keep the full track behind the app's route screen, about one fix a
second with its speed, so the integration reads that track when a trip is over and works the trips
out from it. Reading it does not wake the dashcam or use its mobile data.

- **When:** 3 and 15 minutes after the ignition goes off, and every 30 minutes. The first time it
  goes back 28 days; trips are kept for 35 days.
- **A trip** is one run of the ignition, at least 500 m long. A pause in the track of more than
  2.5 minutes ends it, unless the car reappears elsewhere within half an hour (a tunnel, no reception).
- **Speeding** counts stretches of at least 10 seconds above one limit for all roads: 120 km/h,
  changed under **Configure → General** (*Trips: count as speeding above*). With a
  [road file](#each-roads-own-limit) it is the road's own limit plus 10 km/h instead.
- **The week** starts on Sunday.

`Last trip` carries `start`, `end`, `distance_km`, `duration_min`, `top_speed`, `average_speed`,
`speeding` (stretches), `speeding_seconds`, `speeding_list` (per stretch its `start`, `seconds`, top
`speed`, the road's `limit` and the `road`; `limit` is empty where the map has none), `known_limit_km` and the start and end positions. `Driven today` and
`Driven this week` carry the totals and a `trip_list`, newest first.

When a trip ends the event `proof_plus_trip_finished` is fired with the same fields and the
dashcam's `device_id`:

```yaml
triggers:
  - trigger: event
    event_type: proof_plus_trip_finished
conditions:
  - "{{ trigger.event.data.speeding > 0 }}"
actions:
  - action: notify.persistent_notification
    data:
      message: >-
        Trip of {{ trigger.event.data.distance_km }} km,
        top speed {{ trigger.event.data.top_speed }} km/h
```

### The trips card

![The trips card](examples/images/trips-card.png)

*Invented trips on an invented route. Map © OpenStreetMap contributors.*

The week or today at a glance: distance, number of trips, driving time, top speed, speeding, the
kilometres of each day, and the trips. Choose a day or a trip and the map shows its route, in red
where the car was over the limit. While the ignition is on, the card says so and shows the speed.

The card comes with the integration (1.3.0 and later) and loads by itself. After the restart:

1. Reload the page once (in the mobile app: close it and open it again).
2. Open a dashboard, press edit, **Add card**, and look for **Car Trips**.
3. Choose the dashcam's **Driven this week** sensor. Nothing else is needed.

Or in YAML:

```yaml
type: custom:car-trips-card
entity: sensor.YOUR_DEVICE_driven_this_week
```

The same card comes with the [DDPAI Dashcam](https://github.com/niruse/DDPAI-Dashcam) integration.
With both installed one copy shows both cars, so keep both up to date.

| Option | Description |
|---|---|
| `entity` | **Required.** The dashcam's *Driven this week* sensor |
| `title` | The name at the top |
| `lang` | `he`, `en` or `ru`. Without it, the language of the Home Assistant user |
| `ignition`, `speed` | Sensors for "driving now". Without them, the dashcam's own |
| `last_trip` | The trip shown while the week is still empty. Without it, the dashcam's own |

Set `ignition` and `speed` when another device in the car reports faster, such as a head unit of
the [TEYES integration](https://github.com/niruse/TEYES-Dashcam).

### The route of a trip

The action `proof_plus.get_trip_route` returns the line of one trip for a map. Give it the dashcam
(`device_id`) and the trip's `start` as it stands in `trip_list`. It answers with `points`, each
`[time, latitude, longitude, speed, speeding]`, thinned to what a map needs. The track is read from
the cloud when the action is called; the routes are not stored.

### Each road's own limit

A single limit cannot tell 100 km/h on a 90 road from 100 km/h on a 110 road. With a road file in
the Home Assistant configuration folder, every trip is laid over the roads of
[OpenStreetMap](https://www.openstreetmap.org/copyright) and judged by the limit of the road it was
on. This happens on your own machine; no position is sent anywhere.

Make the file once on a computer with Python, from the country's extract at
[Geofabrik](https://download.geofabrik.de), and copy it to the configuration folder:

```bash
pip install osmium
python tools/build_roads.py israel-and-palestine-latest.osm.pbf proof_plus_roads.db
```

No restart is needed: within half an hour the last 28 days are judged again. Good to know:

- Many roads have no limit in the map. The integration does not guess; there the single limit counts.
  `known_limit_km` says how much of a trip was on roads with a known limit.
- Temporary limits are not in the map, and a limit in the map can be wrong or old.
- Between two close parallel roads the match can pick the wrong one.

Map data © OpenStreetMap contributors, available under the Open Database License.

## Self-check

A self-check mirrors the app's own screen: it judges the SIM, mobile signal, server connection,
ignition and GPS from what the dashcam last reported, and records the result with a timestamp
(`Self-check` and `Self-check last run`). It runs **daily** by default — change or disable that
under **Configure**, or press **Run self-check** at any time.

Signal is graded with the same bands the app uses (excellent down to −96 dBm, good to −104, then
bad), and the result carries `gsm_quality` and each item as attributes. Like the app, ignition and
positioning read as failing while the car is parked — but they do not count towards the overall
result, since a parked car is not a fault.

It reads only values that are polled anyway, so it costs nothing extra and does not wake the camera.

The SD-card and internal storage figures do need a live session, so they are read by **Refresh
settings** rather than on the timer — that is why the app's own self-check takes a while. Once read,
the values are remembered and the self-check reports the card too.

## Troubleshooting

**Live video does not come up** (the camera card stays on its still, or the NVR keeps showing the
standby picture while you drive):

1. **Configure → General → Debug logs** → on. It takes effect at once, without reloading the
   integration, and stays on after a restart.
2. Wait for the next failure, or cause one: open the camera, or turn on the **RTSP live** switch.
3. Open the integration's menu → **Download diagnostics**. `debug_log` holds the newest 500 lines;
   the same lines are in the Home Assistant log.

Every attempt writes its steps with the time each one took: the cloud's answer, the addresses
gathered, the signalling login, the call to the dashcam, its answer, the state of the connection
and the first video frame. An attempt that fails ends with where it stopped, for example
`No video within 30 s (the dashcam did not answer the call, sent 0 address(es), ICE new, connection
new)`: the dashcam never took the call, which is what an out-of-coverage or sleeping dashcam looks
like. The same text is shown in the `error` attribute of the **RTSP live video** sensor.

Logins, session tokens and the feed key are removed from the lines that are kept. Turn the option
off when you are done.

## Notes

- Cloud polling only; nothing is sent to third parties besides the official Proof cloud.
- If you change your Proof password, Home Assistant will prompt to re-authenticate.
- Devices added to your Proof account after setup appear after a Home Assistant restart
  (or by reloading the integration).
- The Proof v5 endpoints require a signed `x-sign` header; this integration generates it, so the
  system clock must be reasonably accurate (the signature embeds the current time).

### How it talks to the cloud

Established by analysing the mobile app's traffic and its (Hermes) JavaScript bundle:

- **Login:** `POST /api/app/v5/user/sendcode` `{"pn":"<phone>","type":"login","locale":"en_us"}`,
  then `POST /oauth/token` with `grant_type=app`, `client_id=app`, `client_secret=api1234`,
  `scope=SCOPE_READ`, `username`, `password` and `vcode`. The access token lasts about a week
  (`expires_in` ≈ 604800). `grant_type=refresh_token` is meant to renew it (the `scope` parameter
  is required, otherwise it fails with `invalid_scope`), but the cloud has been seen to answer
  `invalid_grant` even right after a login — hence the early renewal and the prompt above.
- **Request signing:** every `/api/app/v5/…` request carries an `x-sign` header equal to
  `base64( AES-128-CBC-PKCS7( "Proof|<epoch_ms>|<version>" ) )` with a fixed key and IV the app
  embeds. It encodes a timestamp, not the request body, so it must be regenerated per call and the
  client clock must be roughly correct. `/oauth/token` and `/user/sendcode` do not need it.
- **Signed endpoints:** `user/devices`, `user/profile`, `user/sysconfig`, and `cloud/files` (the
  media list — `type=shake` for impact clips, `type=coll` for collisions; the files themselves are
  then plain unsigned GETs from `fs-p106.2proof.co.il`).
- **Track:** `POST /devapp/track` with the form fields `did`, `st` and `et` (epoch ms) returns every
  fix in that time: `gps.time` (epoch ms), `lat`, `lng` and `speed` (km/h). A week is about 26,000
  fixes and takes some 3 seconds.
- **WebSocket:** `ws://…:8282/imclient` authenticates with just the token
  (`[2,0,{"token":"…","info":{…}}]` → `[1,0,0,{"sid":"…"}]`, no signature). It carries WebRTC
  signalling to the device and generic RPC `[5,<seq>,["s.<method>",…]]`, so a live-video or command
  path may be reachable through it — a possible avenue for future features.
- The cloud appears to keep **one active token per account**, so signing in on the phone can
  invalidate Home Assistant's session and vice-versa.

## Credits

Inspired by [dimagoltsman/ha-proof-dashcam-integration](https://github.com/dimagoltsman/ha-proof-dashcam-integration),
which targeted the older Proof API. This integration was built by analyzing the current
Proof mobile app traffic (API v5).

The speeding rule in the trips follows
[hurrell87/family-locator](https://github.com/hurrell87/family-locator) (MIT).
