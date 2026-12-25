#!/usr/bin/env python3
# usage: signals.py     (JSPE = JS-PE checkout, default ../../JS-PE; run it after gen.py)
# Reads waves.json, writes signals.json (anchor ids and the signal table of every protocol) and ../anchors.txt.
# Pin: pads.py. Direction: the .pad lines and pin actions of the assembled scenario image. Meaning: TEXT below; a signal without one is an error.
import collections, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
JSPE = os.path.abspath(os.environ.get("JSPE", os.path.join(HERE, "../../JS-PE")))
sys.path[:0] = [HERE, os.path.join(JSPE, "scripts"), os.path.join(JSPE, "sw")]
import scn_load                                                                     # noqa: E402
import pads as P                                                                    # noqa: E402

ROWS = {r["id"]: r for r in scn_load.rows()}
HOST = {"clk", "rst_n", "ena", "H_RX", "H_TX", "H_RDY"}                             # the shared table on the page
SPI_TGT = dict(SCK="SPI clock from the controller", CS="Chip select from the controller, low while Cleo is addressed (high in the active-high mode)")

# slug of waves.json: (id after wave-, further ids {id: scenario or None = the whole entry}, {signal or signal@pad: meaning})
TEXT = {
 "uart-transmitter": ("uart-tx", {"uart": None}, {
    "TXD": "Serial data to the partner: idle high, start bit low, data bits, parity if set, stop bit high",
    "CTS": "Clear to send from the partner, low = Cleo may send; only uart-tx-cts looks at it",
    "RXD": "Serial data from the partner; in this mode a receiver runs on a second engine"}),
 "uart-receiver": ("uart-rx", {"uart-gap": "uart-gap-idle"}, {
    "RXD": "Serial data from the partner; the falling edge of the start bit starts the bit timer",
    "RTS": "Request to send, low = the partner may send",
    "LINE_A": "First line of a UART link between two other devices; Cleo only listens",
    "LINE_B": "Second line of that link, the other direction; Cleo only listens"}),
 "spi-controller": ("spi-ctrl", {"spi": None}, {
    "SCK": "SPI clock made by Cleo; idle level and sampling edge follow the mode (0 to 3)",
    "CS": "Chip select, low during a transfer (high in the active-high mode)",
    "MOSI": "Data from Cleo to the target", "MISO": "Data from the target to Cleo",
    "CS0": "Chip select of target 0, low = selected", "CS1": "Chip select of target 1, low = selected",
    "CS2": "Chip select of target 2, low = selected", "CS3": "Chip select of target 3, low = selected"}),
 "spi-target-and-monitor": ("spi-tgt", {}, dict(SPI_TGT,
    MOSI="Data from the controller; a target or a monitor samples it on the SCK edge of the mode",
    MISO="Answer of the target, high-Z while CS is inactive; the monitor only reads it",
    DIN="Data from the previous device of the daisy chain", DOUT="Data to the next device of the chain, high-Z while CS is inactive")),
 "i2c-controller": ("i2c-ctrl", {"i2c": None}, {
    "SCL": "I2C clock, driven low or released by Cleo; the target can hold it low to stretch",
    "SDA": "I2C data: address, data bytes and ACK; changes only while SCL is low, except for START and STOP"}),
 "i2c-target-and-monitor": ("i2c-tgt", {}, {
    "SCL": "I2C clock of the controller; Cleo as target holds it low to stretch until the host is ready",
    "SDA": "I2C data: Cleo as target drives the ACK and the bytes that are read; the monitor only listens"}),
 "rs-485-lin-dmx512-modbus-profibus": ("rs485", {"lin": "lin-ctrl", "modbus": "modbus-rtu"}, {
    "TXD": "Serial data to the bus transceiver, idle high; a long low is the break of LIN and DMX512",
    "DE": "Driver enable of the RS-485 transceiver, high while Cleo sends",
    "RXD": "Serial data from the bus transceiver"}),
 "half-duplex-sdi-12-updi-iso-7816": ("uart-hd", {"sdi12": "sdi12-1200", "updi": "updi-225k", "iso7816": "iso7816-direct"}, {
    "WIRE": "The one wire for both directions; Cleo releases it when it is not sending",
    "IO": "Card I/O line for both directions, with a pull-up; pulled low after a character to report a parity error"}),
 "irda": ("irda", {}, {
    "IR_TXD": "To the LED driver of the transceiver: a short high pulse for each 0 bit, nothing for a 1",
    "IR_RXD": "From the transceiver: a short low pulse for each 0 bit"}),
 "3-wire-and-dual-spi": ("spi-hd", {"spi-3wire": "spi-hd-mode0", "spi-dual": "spi-dual-read", "qspi": "qspi-read"}, {
    "SCK": "SPI clock: made by Cleo, or by the controller when Cleo is the 3-wire target", "CS": "Chip select, low during a transfer",
    "IO0": "Shared data line: command and address out, then data in; bit 0 of each pair or nibble in dual and quad reads",
    "IO1": "Second data line of dual and quad transfers; unused in 3-wire modes",
    "IO2": "Third data line of a quad read, from the flash", "IO3": "Fourth data line of a quad read, from the flash",
    "SDIO": "One data line for both directions: Cleo reads the command, then drives the answer",
    "SK": "Clock from the controller", "DI": "Data from the controller to Cleo", "DO": "Data from Cleo to the controller, high-Z when unused"}),
 "microwire": ("microwire", {}, {
    "SK": "Microwire clock, made by the controller", "CS": "Chip select, high during a transfer (low in the National frame mode)",
    "DI": "Command, address and data into the memory device", "DO": "Data out of the memory device, also its ready signal after a write"}),
 "ti-ssi": ("ti-ssi", {}, {
    "SCK": "Serial clock, made by the controller", "FS": "Frame sync: one clock high before the first bit of a word",
    "TXD": "Data sent by Cleo", "RXD": "Data received by Cleo"}),
 "spi-flash-and-sd-card": ("spi-flash", {}, {
    "SCK": "SPI clock: from the controller when Cleo is the flash, made by Cleo for the SD card", "CS": "Chip select, low during a command",
    "MOSI": "Data from controller to device: command, address, data; also an output of the flash in a dual read",
    "MISO": "Data from device to controller"}),
 "uart-spi-and-i2c-bridges": ("bridge", {}, {
    "RXD": "UART input: each byte received here goes out on SPI", "SCK": "SPI clock made by Cleo", "CS": "Chip select, low while a byte is sent",
    "MOSI": "The UART byte, now as SPI data", "SCL": "I2C clock of the controller; held low to stretch while the UART side is busy",
    "SDA": "I2C data: the bytes written here go out on the UART", "TXD": "UART output with the bytes written over I2C"}),
 "usb-low-speed": ("usb-ls", {"usb": None}, {
    "DP": "D+ of the USB pair. J (idle): D+ low, D- high. K: the opposite. Both low: end of packet",
    "DM": "D- of the USB pair", "PULLUP": "Drives the 1.5 kOhm pull-up on D-; high = the device shows itself to the host"}),
 "10base-t-ethernet": ("ethernet", {}, {
    "TXP": "Positive half of the transmit pair, to the line driver: Manchester bits and link pulses, low when idle",
    "TXN": "Negative half of the transmit pair: the inverse of TXP while a frame is sent, low when idle",
    "RXD": "Received line from the comparator: Manchester bits and link pulses",
    "LED": "Link state, high = link up", "TX_CLK": "Transmit clock from the PHY (MII)", "TX_EN": "Transmit enable, high during a frame (MII)",
    "TXD0": "Bit 0 of the transmit nibble (MII)", "TXD1": "Bit 1 of the transmit nibble (MII)",
    "TXD2": "Bit 2 of the transmit nibble (MII)", "TXD3": "Bit 3 of the transmit nibble (MII)"}),
 "mdio": ("mdio", {}, {
    "MDC": "Management clock, made by the station", "MDIO": "Management data with a pull-up: the station sends the address, the side that owns the data drives the 16 data bits"}),
 "can": ("can", {}, {
    "CAN": "The bus as one wire with a pull-up: low = dominant (0), high = recessive (1)",
    "TXD": "To the CAN transceiver, low = dominant", "RXD": "From the CAN transceiver: the state of the bus, low = dominant"}),
 "jtag": ("jtag", {}, {
    "TCK": "Test clock, made by the controller", "TMS": "Mode select: steps the state machine of the test port on each rising TCK edge",
    "TDI": "Data into the device", "TDO": "Data out of the device, high-Z when nothing is shifted", "TRST": "Test reset, low = reset"}),
 "swd-and-swo": ("swd", {"swo": "swo-man"}, {
    "SWCLK": "Debug clock, made by the debug host", "SWDIO": "Debug data for both directions: request, then ACK and data, with a turnaround clock in between",
    "SWO": "Trace output of the target, one line"}),
 "swim": ("swim", {}, {"SWIM": "Single-wire debug line with a pull-up, both directions: a short low is a 1, a long low is a 0"}),
 "ps-2": ("ps2", {}, {
    "CLK": "Clock, made by the device; the host holds it low to stop the device or to ask for a transfer",
    "DATA": "Data: start bit, 8 bits LSB first, odd parity, stop bit"}),
 "manchester-and-differential-manchester": ("manchester", {"dman": "dman-tx-one0"}, {
    "TX": "Manchester output: an edge in the middle of every bit, its direction is the value", "RX": "Manchester input, timed from the mid-bit edges",
    "LINE@uo6": "Differential Manchester output: an edge in the middle of every bit, a further edge at its start gives the value",
    "LINE@ui6": "Differential Manchester input"}),
 "dali": ("dali", {}, {
    "TX@uo6": "Cleo as controller, to the bus interface: Manchester bits, high = idle", "RX@ui6": "Cleo as controller, from the bus interface: the answer of the gear",
    "TX@uo7": "Cleo as control gear, to the bus interface: its one-byte answer", "RX@ui5": "Cleo as control gear, from the bus interface: the command of the controller"}),
 "hdmi-cec": ("hdmi-cec", {"cec": None}, {
    "CEC@uio4": "The CEC wire with a pull-up; Cleo as initiator sends, the follower pulls the ACK bit low",
    "CEC@uio7": "The CEC wire with a pull-up; Cleo as follower listens and pulls the ACK bit low"}),
 "j1850": ("j1850", {}, {"TXD": "To the bus transceiver, high = drive the bus active", "RXD": "From the bus transceiver, high = the bus is active"}),
 "i2s": ("i2s", {}, {
    "BCLK": "Bit clock, made by Cleo", "WS": "Word select: low = left channel, high = right, one bit ahead of the data",
    "SD": "Audio data from Cleo, MSB first", "SDIN": "Audio data to Cleo; used only in the duplex mode"}),
 "s-pdif": ("spdif", {}, {
    "SPDIF@uo6": "Digital audio output, biphase mark: an edge at every bit start, a further one in the middle for a 1",
    "SPDIF@ui6": "Digital audio input, biphase mark; polarity does not matter"}),
 "tm1637": ("tm1637", {}, {"CLK": "Clock to the display driver", "DIO": "Data to the display driver with a pull-up; the driver pulls it low for the ACK"}),
 "irig-b": ("irig-b", {}, {
    "IRIG@uo6": "Time code output: 10 ms elements, the length of the high pulse gives 0, 1 or a marker", "IRIG@ui6": "Time code input",
    "PPS@ui7": "One pulse per second from a reference, can start the frame; not used in this mode", "PPS@uo7": "One pulse per second made by Cleo from the received code"}),
 "smpte-ltc": ("ltc", {}, {
    "LTC@uo6": "Time code output, biphase mark, 80 bits per video frame", "LTC@ui6": "Time code input; polarity does not matter"}),
 "spacewire": ("spacewire", {}, {
    "D@uo6": "Data to the line driver", "S@uo7": "Strobe to the line driver: changes in every bit where the data does not",
    "D@ui6": "Data from the line receiver", "S@ui5": "Strobe from the line receiver; data and strobe together give the clock"}),
 "ws2812-and-sk6812": ("ws2812", {}, {"DOUT": "LED data: every bit starts high, the length of the high part gives 0 or 1; a long low latches the colours"}),
 "apa102": ("apa102", {}, {"CKI": "Clock to the LED string, idle low", "DI": "Data to the LED string: changes when the clock falls, read when it rises"}),
 "dshot": ("dshot", {}, {"ESC": "Throttle frame to the motor controller: 16 bits, high for 3/8 of a bit = 0, for 3/4 = 1"}),
 "pwm-servo-and-ppm": ("pwm", {}, {"PWM": "Pulse output: the width of the high part is the value", "PPM": "Several servo channels in one line: the distance from pulse to pulse is the value"}),
 "quadrature": ("quadrature", {}, {
    "A@uo6": "First encoder phase, made by Cleo", "B@uo7": "Second encoder phase, a quarter period apart; which one leads gives the direction",
    "A@ui5": "First encoder phase, read by Cleo", "B@ui6": "Second encoder phase, read by Cleo; the count goes up when A leads"}),
 "step-and-direction": ("stepdir", {}, {
    "STEP": "One high pulse per motor step", "DIR": "Direction, set before the first step of a move", "ESTOP": "Emergency stop, high = stop at once"}),
 "infrared-remote-control": ("ir", {"nec": "nec-rx"}, {
    "IR_LED": "To the LED driver: bursts of the carrier (36, 38 or 40 kHz), high = LED on",
    "IR_LOOP": "Not used by the program: the LED line looped back by the test bench",
    "IR_IN@ui6": "Output of an infrared receiver module, low while it sees the carrier", "IR_IN@ui0": "Output of an infrared receiver module, low while it sees the carrier"}),
 "hc-sr04": ("hcsr04", {}, {
    "TRIG@uo6": "Trigger pulse to the sensor", "ECHO@ui6": "Echo from the sensor: the high time is the distance",
    "TRIG@ui5": "Trigger pulse from the controller; Cleo plays the sensor", "ECHO@uo7": "Echo made by Cleo: the high time is the distance"}),
 "1-wire": ("1-wire", {"onewire": None}, {
    "DQ@uio4": "The one data wire with a pull-up; Cleo as controller starts every bit with a low pulse", "DQ@uio7": "The one data wire with a pull-up; Cleo as device answers in the slots of the controller"}),
 "dht22": ("dht", {}, {
    "DATA@uio4": "The one data wire with a pull-up: start pulse from Cleo, then 40 bits from the sensor", "DATA@uio7": "The one data wire with a pull-up; Cleo plays the sensor and sends the 40 bits"}),
 "hx711": ("hx711", {}, {
    "PD_SCK@uo6": "Clock to the converter; held high it powers the part down", "DOUT@ui6": "Data from the converter: low = ready, then 24 bits, MSB first",
    "PD_SCK@ui5": "Clock from the controller; Cleo plays the converter", "DOUT@uo7": "Data from Cleo as the converter: high = not ready, then 24 bits"}),
 "ssi-and-biss-c": ("ssi", {}, {
    "MA@uo6": "Clock to the encoder, idle high", "SLO@ui6": "Position data from the encoder",
    "MA@ui5": "Clock from the controller; Cleo plays the encoder", "SLO@uo7": "Position data from Cleo as the encoder, idle high"}),
 "sent": ("sent", {}, {
    "SENT@ui6": "Sensor line: the time from one falling edge to the next is a 4-bit value", "SENT@uo6": "Sensor line made by Cleo: the time from one falling edge to the next is a 4-bit value"}),
 "psi5": ("psi5", {}, {
    "DATA@uo6": "To the current-loop transmitter: Manchester bits, high = sink current", "SYNC": "Sync pulse from the control unit, seen by a comparator; used only in psi5-tx-sync",
    "DATA@ui6": "From the current comparator: Manchester bits, high = the sensor sinks current"}),
 "wiegand": ("wiegand", {}, {
    "D0@uo6": "A low pulse here is a 0; idle high", "D1@uo7": "A low pulse here is a 1; idle high",
    "D0@ui5": "From the reader: a low pulse is a 0", "D1@ui6": "From the reader: a low pulse is a 1"}),
 "pulse-and-frequency-meter": ("meter", {}, {"IN": "The signal to measure; Cleo never drives it"}),
 "tdm": ("tdm", {}, {
    "TX_BCLK": "Bit clock of the transmitter, made by Cleo", "TX_FS": "Frame sync of the transmitter: high for one bit before slot 1",
    "TX_SD": "Data of the transmitter: 8 slots of 16 bits, MSB first", "RX_BCLK": "Bit clock into the receiver",
    "RX_FS": "Frame sync into the receiver", "RX_SD": "Data into the receiver, read when the clock rises"}),
 "lpc": ("lpc", {}, dict({"LCLK": "Bus clock, made by Cleo as host", "LFRAME": "Start of a cycle, active low"},
    **{"LAD%d" % k: "Bit %d of the shared command, address and data nibble; released for the answer of the peripheral" % k for k in range(4)})),
 "em4100": ("em4100", {}, {"TAG_OUT": "Tag side, to the load modulator: Manchester bits, the 64-bit frame repeats", "READER_IN": "Reader side, from the demodulator: the same code"}),
 "qi": ("qi", {}, {"TX_MOD": "Power receiver side, to the load switch: biphase bits at 2 kbit/s", "RX": "Power transmitter side: the demodulated line, either polarity"}),
 "maple": ("maple", {}, {
    "SDCKA": "One of two lines that take turns as clock and data; released while the device answers", "SDCKB": "The other line; when it falls, SDCKA holds the data bit"}),
 "several-protocols-at-once": ("multi", {}, {
    "TXD": "UART transmitter", "CTS": "Clear to send of the UART transmitter; not used in these runs", "RXD@ui7": "UART receiver", "RXD@ui1": "UART receiver, on the pin of the echo demo",
    "RXD@ui0": "UART receiver, moved here because the monitor uses ui[7]", "RXD@uio2": "Received Ethernet line from the comparator: link pulses",
    "SCK": "SPI clock", "CS": "SPI chip select, low during a transfer", "MOSI": "SPI data from controller to target", "MISO": "SPI data from target to controller",
    "SCL": "I2C clock with a pull-up", "SDA": "I2C data with a pull-up", "TGT_SCL": "I2C clock at the target engine, wired to uio[6] outside the chip", "TGT_SDA": "I2C data at the target engine, wired to uio[5] outside the chip",
    "CAN": "CAN bus as one wire: low = dominant (0), high = recessive (1)", "LINE_A": "First UART line, listened to by the monitor", "LINE_B": "Second UART line, listened to by the monitor",
    "IN": "The signal measured by the pulse meter and the frequency counter together",
    "TCK": "JTAG clock from the controller engine", "TMS": "JTAG mode select", "TDI": "JTAG data into the device engine", "TDO": "JTAG data from the device engine back to the controller engine",
    "SWCLK": "SWD clock from the host engine", "SWDIO": "SWD data, shared by the host engine and the device engine",
    "HOST_CLK": "PS/2 clock at the host engine", "HOST_DATA": "PS/2 data at the host engine", "DEV_CLK": "PS/2 clock at the device engine, wired to uio[6] outside the chip", "DEV_DATA": "PS/2 data at the device engine, wired to uio[5] outside the chip",
    "MDC": "Management clock from the station engine", "MDIO": "Management data at the station engine", "PHY_MDC": "Management clock at the PHY engine, wired to uio[4] outside the chip", "PHY_MDIO": "Management data at the PHY engine, wired to uio[5] outside the chip",
    "TXP": "Link pulses to the line driver", "TXN": "Negative half of the transmit pair, held low by the link-pulse program", "LED": "Link state, high = link up"}),
 "fault-injection": ("fault", {}, {
    "TXD": "UART output with the injected fault", "CTS": "Clear to send; not used in this run", "SCK": "SPI clock from the controller", "CS": "Chip select from the controller, low while Cleo is addressed",
    "MOSI": "SPI data from the controller", "MISO": "SPI answer of Cleo with the injected fault", "SCL": "I2C clock of the controller; Cleo can hold it low",
    "SDA": "I2C data; Cleo's part carries the injected fault", "CAN": "CAN bus as one wire: low = dominant; the frame of Cleo carries the injected fault"}),
}


def programs(sid):
    return [x[:-2] for x in ROWS[sid]["program"].split() if x.endswith(".s")] or ["none"]


def pad_of(sid):
    # as pad_rows() in gen.py, name -> pad
    opt = dict(x.split("=") for x in re.findall(r"\w+=\w+", ROWS[sid]["options"]))
    out = {}
    for p in programs(sid) if programs(sid) != ["none"] else ["eth_rx"]:
        for x in P.PADS[p].split(","):
            if x.strip():
                pad, name = re.sub(r"\{(\w+):(\w+)\}", lambda m: opt.get(m[1], m[2]), x.strip()).split(" ")
                out.setdefault(pad, name)
    out.update(x.strip().split(" ") for x in P.BY_ID.get(sid, "").split(",") if x)
    return {n: p for p, n in out.items()}


def image(sid, memo={}):
    # pad owners {pad index: configuration}, pins that some instruction releases, pads that some engine reads
    if sid not in memo:
        img, own, rel, read = scn_load.image(ROWS[sid]), {}, set(), {}
        if img:
            seq = [(e, w) for e, d in img.engines.items() for w, _, _ in d["init"]] + [(img.owner.get(a), w) for a, w in sorted(img.words.items())]
            li = {}
            for e, d in img.engines.items():
                own.update(d["pads"])
            for e, w in seq:
                i, q = scn_load.decode(w)
                n = i and i["name"]
                if n == "li":
                    li[e, q["rd"]] = q["imm"]
                elif n == "lih":
                    li[e, q["rd"]] = li.get((e, q["rd"]), 0) & 255 | (q["imm"] & 255) << 8
                elif n == "wcfg" and q["creg"] in (3, 4):
                    v = li.get((e, q["rs"]), 0)
                    for b in (v & 31, v >> 8 & 31):
                        read.setdefault(b, set()).add(e)
                elif i and q.get("aa") == 3:
                    rel.add((e, q["pa"]))
        memo[sid] = own, rel, read
    return memo[sid]


# one engine answers another on the chip: the pad is an output of the answering engine
ANSWER = {("multi-spi-pair-mon", "MISO"), ("multi-jtag-pair", "TDO")}


def direction(sid, name, pad):
    if re.match(r"ui\d", pad):
        return "input"
    own, rel, read = image(sid)
    k = int(pad[-1]) + (8 if pad[:3] == "uio" else 0)
    if k not in own:
        if k < 8:
            raise SystemExit("%s: %s %s is an output nobody drives" % (sid, name, pad))
        return "input"
    c = own[k]
    if c & 0x20:
        return "open drain"
    if (c >> 2 & 3, c & 3) not in rel:
        return "output"
    return "input and output" if k in read and (sid, name) not in ANSWER else "output or high-Z"


def pin(pad):
    return re.sub(r"(\d)$", r"[\1]", pad)


def shown_in(ids, all_ids, scen):
    # the fewest programs that tell these panels from the others, else the scenario names
    if not scen:
        rest = {x for i in all_ids if i not in ids for x in programs(i)}
        left, pick = set(ids), []
        while left:
            c = collections.Counter(x for i in left for x in programs(i) if x not in rest and x != "none")
            if not c:
                break
            pick.append(max(c, key=lambda x: (c[x], x)))
            left -= {i for i in left if pick[-1] in programs(i)}
        if not left:
            return ", ".join(x + ".s" for x in sorted(pick))
    return ", ".join(ids) if len(ids) <= 6 else ""


def table(w):
    slug, text = w["slug"], TEXT[w["slug"]][2]
    scen = slug == "several-protocols-at-once"
    rows, used = collections.OrderedDict(), set()
    ids = list(dict.fromkeys(p["id"] for p in w["panels"]))
    for p in w["panels"]:
        for s in p["strips"]:
            for n, k in s["rows"]:
                if k == "s" and n not in HOST:
                    pad = pad_of(p["id"])[n]
                    d = rows.setdefault((n, pad), collections.OrderedDict()).setdefault(direction(p["id"], n, pad), [])
                    if p["id"] not in d:
                        d.append(p["id"])
    out = []
    for (n, pad), d in rows.items():
        key = n + "@" + pad if n + "@" + pad in text else n
        if key not in text:
            raise SystemExit("%s: no meaning for %s on %s" % (slug, n, pad))
        used.add(key)
        mine = [i for i in ids if any(i in x for x in d.values())]
        if len(d) == 1:
            where = next(iter(d))
        else:
            ds = sorted(d.items(), key=lambda x: -len(x[1]))
            parts = [(k, shown_in(v, [i for i in mine if i not in v], scen)) for k, v in ds]
            where = ", ".join(k + (" (%s)" % t if t else "") for k, t in parts)
        out.append(dict(signal=n, pin=pin(pad), direction=where, meaning=text[key], only="" if len(mine) == len(ids) else shown_in(mine, ids, scen)))
    if set(text) - used:
        raise SystemExit("%s: meaning without a signal: %s" % (slug, sorted(set(text) - used)))
    return out


def main():
    waves = json.load(open(os.path.join(HERE, "waves.json")))
    page = open(os.path.join(HERE, "../index.html")).read()
    lines, sig, seen = [], {}, set()

    def new(i, kind, title):
        if i in seen:
            raise SystemExit("id twice: " + i)
        seen.add(i)
        lines.append("%s\t%s\t%s" % (i, kind, title))
        return i

    for i in re.findall(r'<section id="([^"]+)"', page):
        new(i, "section", re.search(r'<section id="%s"[^>]*>\s*<h2>([^<]*)' % i, page)[1])
    new("parts", "same as", "wiring")
    new("physical", "same as", "implementation")
    new("wave-host-link", "protocol", "Clock, reset and host link: the table for every panel")
    for s in json.load(open(os.path.join(HERE, "../manifest.json")))["sections"]:
        for i in s["items"]:
            new(i["id"], "diagram", i["title"])
    names = {"wave-" + TEXT[w["slug"]][0] for w in waves} | {"wave-" + a for w in waves for a in TEXT[w["slug"]][1]}
    for w in waves:
        base, also, _ = TEXT[w["slug"]]
        e = dict(id=new("wave-" + base, "protocol", w["title"]), also=[], panels={}, signals=table(w))
        for n, p in enumerate(w["panels"]):
            i = "wave-" + (base + "-start-up" if not p.get("win") else p["id"])
            e["panels"][str(n)] = [new(i + ("-mode" if i in names else ""), "panel", w["title"] + ", " + ("start-up" if not p.get("win") else p["id"]))]
        # more names for the same places: protocol names, the names used before, and one per program
        for a, sid in list(also.items()) + [(w["slug"], None)]:
            if "wave-" + a in seen:
                continue
            new("wave-" + a, "same as", next((x[0] for n, x in e["panels"].items() if sid and w["panels"][int(n)].get("win") and w["panels"][int(n)]["id"] == sid), e["id"]))
            if sid:
                next(x for n, x in e["panels"].items() if w["panels"][int(n)].get("win") and w["panels"][int(n)]["id"] == sid).append("wave-" + a)
            else:
                e["also"].append("wave-" + a)
        sig[w["slug"]] = e
    for w in waves:
        if w["slug"] in ("several-protocols-at-once", "fault-injection"):
            continue
        for n, p in enumerate(w["panels"]):
            for q in programs(p["id"]) if p.get("win") else []:
                i = "wave-" + q.replace("_", "-")
                if q != "none" and i not in seen:
                    ids = sig[w["slug"]]["panels"][str(n)]
                    new(i, "same as", ids[0])
                    ids.append(i)
    json.dump(sig, open(os.path.join(HERE, "signals.json"), "w"), indent=1, ensure_ascii=False)
    with open(os.path.join(HERE, "../anchors.txt"), "w") as f:
        f.write("# id, kind, title (or the id it is the same place as). Address: https://notcleo.github.io/cleo-gallery/#<id>. Written by waves/signals.py\n")
        order = {"section": 0, "protocol": 1, "same as": 2, "panel": 3, "diagram": 4}
        f.write("\n".join(sorted(lines, key=lambda x: order[x.split("\t")[1]])) + "\n")
    print(collections.Counter(x.split("\t")[1] for x in lines), sum(len(e["signals"]) for e in sig.values()), "signal rows")


if __name__ == "__main__":
    main()
