# UVLink

**Send messages, forms, photos and small files by radio, with no internet and no cell service.**

UVLink runs on your computer and talks through a two-way radio plugged into it. It works on **MURS**, the license-free radio service, and has a **HAM mode** for licensed amateur radio operators on 2 m and 70 cm.

Version 0.1.2-dev (test version).

---

## What you need

- A Windows or Mac computer
- A **BTech MURS-V2 or MURS-V1** radio (for HAM mode: a BTech or other ham radio, such as a UV-5R)
- A radio interface cable or box with a **Kenwood 2-pin plug**. Ask your group's setup person which one to get.

> ⚠️ **MURS mode needs a MURS-certified radio** such as the MURS-V2. UV-5Rs and other ham radios are **not** allowed on MURS channels.

---

## Installing

The first install needs the internet once, to download Python (about 30 MB). Everything else is in the zip.

**Windows**
1. Unzip **UVLink-Windows.zip**.
2. Double-click **Install UVLink**. If Windows asks whether to run it, choose **Run** (or **More info › Run anyway**).
3. Double-click the **UVLink** icon on your desktop.

**Mac**
1. Unzip **UVLink-Mac.zip**.
2. **Right-click** **Install UVLink** and choose **Open**. The first time, your Mac may warn about an unknown developer; choose **Open** again.
3. Double-click the **UVLink** icon on your desktop.
4. When your Mac asks whether UVLink can use the **microphone**, click **Allow**. That's how UVLink hears the radio.

**Linux:** run `./install_linux.sh` in the UVLink folder.

**Updating:** click **Update** at the top of the window. UVLink downloads the new version, closes, installs it and opens again. Your settings and messages stay. UVLink also checks for a new version when it starts and every 8 hours (over the internet, never the radio). When one is ready, the button says **Update ready** and UVLink asks first. Nothing installs until you click **Update now**.

**Removing:** double-click **Uninstall UVLink**.

---

## First-time setup

UVLink walks you through it the first time it opens (you can run it again from **Menu › Setup**):

1. **Your station:** choose MURS or HAM. In MURS mode, type the station name your group gave you, such as `RED-3`. In HAM mode, type your call sign.
2. **Sound card:** pick the radio interface.
3. **Transmit (PTT):** pick how the computer keys the radio, then click **Test transmit**. With a **Digirig**, use **Serial port RTS**. UVLink finds the Digirig by itself every time it starts, even if Windows gives it a different COM number, and sets it up for you. Turn the radio's own VOX **off** when you use a serial or USB PTT cable.
4. **Audio level:** leave the starting level at 50% unless you know better. You don't have to test anything here. While you use UVLink, stations that answer you tell it how loud you sound, and UVLink turns your level up or down in small steps by itself. It also learns what a quiet channel sounds like on its own. Keep the radio's squelch closed (normal).
5. **Channel and theme.**

---

## MURS channels

When UVLink tells you to change channels, set that **channel number** on your radio. The frequency is shown in case your radio has been reprogrammed.

| Channel | Frequency | Notes |
|---|---|---|
| 1 | 151.820 MHz | |
| 2 | 151.880 MHz | |
| 3 | 151.940 MHz | |
| 4 | 154.570 MHz | **Best for data** |
| 5 | 154.600 MHz | **Best for data** |

---

## Using UVLink

- **Send a message:** on **Send**, pick a station (or **All stations**), type your message and click **Send**.
- **Send a photo or file:** click **Attach**. Photos are shrunk automatically: pick **Small**, **Medium** or **Large**. Before anything with a file is sent, UVLink shows how long it will take on the air. Click **Send** or **Cancel**.
- **Inbox and Sent:** new messages show as **Inbox (2)** until you open them. Pictures show right in the message; click one to see it bigger. Switch to **Sent** to see what you sent. Messages stay, even after UVLink closes, until you click **Delete** (or **Delete all**).
- **While a transfer runs**, a bar at the top shows who it's with, the file, how far along it is and about how long is left.
- **Missing parts:** if part of a transfer didn't come through, it shows in the Inbox. Click **Ask for missing parts** and the sender's station sends only what's missing. If the other station doesn't answer, UVLink tells you.
- **Roll call:** on **Net / Roll call**, net control clicks **Roll call**. Everyone else clicks **Check in** when it pops up.
- **Who hears me?:** asks the other stations to answer, so you can see who hears you.
- **Get file:** type the file name and click **Get**. A station that has it offers it, and UVLink fetches it from one station.
- **Forms:** on **Forms**, fill one in and click **Send form**.
- **Stations heard:** shows who you're receiving and how well. The stations heard in the last 10 minutes also show along the top, with a dot for how strong they are.
- **STOP:** the big red button stops transmitting immediately.

### At station (MURS mode only)

The badge at the top shows **At station** with a countdown while you're using UVLink. It turns on by itself when you click, type or load files in UVLink. After 5 minutes with no activity, a small window asks **I'm still here**. One click keeps it on.

---

## How UVLink works in MURS mode (official release)

- Nothing transmits unless the operator clicks, **except** while **At station** is on.
- **At station** turns on only from the operator's own activity in UVLink (clicks, typing, loading files). It turns off 7 minutes after the operator's last activity, or 7 minutes after a transfer the operator started has finished, whichever is later. Transfers UVLink answers automatically don't extend it. It's always off when UVLink starts. This limit is fixed, not a setting.
- While **At station** is on, UVLink only sends files this station created, resends missing parts of its own files, offers in a Get file turn, asks for missing parts of a file it is receiving, and says "got it".
- UVLink never relays or forwards messages or files for other stations in MURS mode.
- Roll call check-ins are always a click.
- UVLink waits for a clear channel before it transmits.
- Network ON does not exist in MURS mode.

Versions not downloaded from github.com/MRVDA/UVLink may have been changed by others.

---

## HAM mode

- Enter your call sign to turn on HAM mode. It is sent with every transmission.
- Works on 2 m (144.1–148 MHz) and 70 cm (420–450 MHz) frequencies that you enter in Setup.
- Works with regular ham radios such as the UV-5R.
- **HAM mode and MURS mode can't talk to each other.**
- **Via:** on the Send screen you can send a message through another station that has Network ON.

### Network ON / OFF (HAM mode only)

- **Network ON** means UVLink **sends, answers and relays file transfers automatically**, without asking you. It does **not** mean you're on the air or listening on a frequency.
- **Network OFF** means nothing transmits unless you click. There is no At station in HAM mode.
- UVLink remembers the switch: if Network ON was on when you closed UVLink, it's on when you open it.

---

## Speeds

UVLink picks the speed by itself from how well it hears the other station:

| Speed | Kind | Raw speed |
|---|---|---|
| UV1 | AFSK 1200 | 1200 bit/s, works on any radio |
| UV2 | QPSK | 2400 bit/s, good signals |
| UV3 | 8PSK | 4800 bit/s, strong signals and radios with clean audio |

If a radio can't pass the faster speeds, set **Menu › Settings and limits › Fastest speed** to 1 or 2.

---

## Limits (Menu › Settings and limits)

These apply only to what **you send**. Receiving has no limits.

- Largest file to send: 20 KB (up to 30 KB). A Large photo is about 20 KB.
- Longest time per transfer: 5 minutes

---

## Where your things are saved

Your Inbox and Sent messages stay inside UVLink until you delete them. To keep a copy as a normal file, click **Save**. It goes in **Documents › UVLink**:

| Folder | What's in it |
|---|---|
| **Messages** | Text messages you saved |
| **Files** | Photos and other files you saved |
| **Forms** | Forms you saved (they open in your web browser and print cleanly) |
| **Drafts** | Messages you started but haven't sent |

Everything opens with a double-click. **Menu › Open saved files folder** takes you there.

---

## Privacy

**UVLink keeps no logs.**

- No record of activity is kept: no times, no list of stations heard, no record of what was sent on the air or when.
- **Stations heard** clears when UVLink closes.
- Your messages and files stay until you delete them.
- Photos have their hidden details (location, date, phone model) removed before sending.

---

## LAN test (no radios)

To try UVLink between two computers on the same home network: in **Setup › Sound card**, tick **LAN test** on both computers. The audio goes over the network instead of a radio. Windows may ask whether Python can use the network; click **Allow**.

---

## Themes

**Menu › Theme**. All themes are dark and low-glare. STOP is always red.

- **Ladies:** Rose, Lavender dusk, Teal garden
- **Gentlemen:** Brass, Hunter green, Mahogany
- **Tactical:** Olive drab (default), Desert, Maritime, Night (red) for keeping your night vision

---

## Troubleshooting

| Problem | Try this |
|---|---|
| Radio doesn't transmit | Re-run the transmit test in Setup. Turn the radio's built-in VOX **off** when using a PTT cable. |
| Others can't decode you | Send a few messages to two or more stations so UVLink can adjust your level. If it still fails, lower the starting level in Setup › Audio level. |
| Can't decode others | Turn the radio volume to about half. Use channel 4 or 5. |
| UVLink never transmits ("waiting for a clear channel") | Close the radio's squelch. UVLink learns the quiet channel within a minute or two of listening. |
| Slow transfers | Normal on weak signals. Move higher, or use a better antenna. |
| Mac: UVLink hears nothing | Open **System Settings › Privacy & Security › Microphone** and turn on UVLink. |
| "UVLink is already open" | Only one copy runs at a time. Look for it on the taskbar or Dock. |

---

## License

GPL-3.0. Copyright MRVDA. See the LICENSE file.
