from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from booster.game.izumo_keys import IzumoKeyStore
from booster.izumo import mmf
from booster.izumo.budget import Budget
from booster.izumo.codec import decode_varint, encode_varint
from booster.izumo.crypto import WINDOW_US, IzumoCrypt, now_us, rocca_head, unpack_payload

FRAME = 0x02
REGISTER = 0x03
PIA_MAGIC = b"\x32\xab\x98\x64"
REG_FIXED = 1 + 8 + 12 + 8 + 40
LIVE_S = 12.0
FORGET_S = 300.0
UNKNOWN_RATE = 100.0
UNKNOWN_BURST = 200.0
MAX_NOTED = 512
MAX_BUCKETS = 4096
MAX_DATAGRAM = 2048
BLOCK = 32
HEAD_COST = 21 * BLOCK
TAG_COST = 40 * BLOCK
NEAR_RATE, NEAR_BURST = 96 * 1024, 128 * 1024
FAR_RATE, FAR_BURST = 96 * 1024, 128 * 1024
REG_RATE, REG_BURST = 5.0, 20.0
TALKING_S = 0.25
INDEX_S = 0.2
TRIED_S = 2.0
MAX_TRIED = 1024
MAX_IPS = 4
PLAYER_RATE, PLAYER_BURST = 600.0, 1800.0
PLAYER_BYTES, PLAYER_BYTES_BURST = 512 * 1024, 1024 * 1024
REPLAY_US = 10_000_000
MAX_SEEN = 2048
PURGE_S = 600.0

@dataclass(frozen=True)
class Registration:
    uid: int
    pub: bytes
    nonce: bytes
    token: bytes
    sid2: int
    version: int
    frame: bytes

def parse_register(data: bytes) -> Registration | None:
    if len(data) < REG_FIXED + 2 or data[0] != REGISTER:
        return None
    sid2, pos = decode_varint(data, REG_FIXED)
    if sid2 < 0:
        return None
    version, pos = decode_varint(data, pos)
    if version < 0:
        return None
    return Registration(uid=int.from_bytes(data[1:9], "little"), pub=bytes(data[9:21]),
                        nonce=bytes(data[21:29]), token=bytes(data[29:69]), sid2=sid2,
                        version=version, frame=bytes(data[pos:]))

@dataclass
class Tried:
    until: float
    pubs: set = field(default_factory=set)
    order: list | None = None

class Replay:

    __slots__ = ("top", "seen", "limit")

    def __init__(self):
        self.top, self.seen, self.limit = 0, set(), MAX_SEEN

    def accept(self, ts: int, live: bool) -> bool:
        late = ts <= self.top - REPLAY_US
        if ts in self.seen or (live and late):
            return False
        self.seen.add(ts)
        self.top = ts if late else max(self.top, ts)
        if len(self.seen) > self.limit:
            self.seen = {t for t in self.seen if t > self.top - REPLAY_US}
            self.limit = max(MAX_SEEN, 2 * len(self.seen))
        return True

@dataclass
class Peer:
    uid: int
    pub: bytes
    ctx: IzumoCrypt
    addr: tuple[str, int] | None = None
    last_rx: float = 0.0
    seen: float = 0.0
    sid2: int = 0
    rx: int = 0
    tx: int = 0
    counts: dict = field(default_factory=dict)
    ips: tuple = ()
    created: float = 0.0
    refused: Budget = field(default_factory=lambda: Budget(REG_RATE, REG_BURST))
    replay: Replay = field(default_factory=Replay)
    packets: Budget = field(default_factory=lambda: Budget(PLAYER_RATE, PLAYER_BURST))
    volume: Budget = field(default_factory=lambda: Budget(PLAYER_BYTES, PLAYER_BYTES_BURST))

    def __post_init__(self) -> None:
        self.sid = encode_varint(self.uid)

    def seen_at(self, ip: str) -> None:
        if ip and self.ips[:1] != (ip,):
            self.ips = (ip, *(i for i in self.ips if i != ip))[:MAX_IPS]

    def live(self, now: float | None = None) -> bool:
        return self.addr is not None and ((now or time.monotonic()) - self.last_rx) < LIVE_S

class Station(asyncio.DatagramProtocol):

    def __init__(self, keys: IzumoKeyStore, log: Callable[[str, str], None],
                 handler: Callable[[int, str, dict], None] | None = None):
        self.keys = keys
        self.log = log
        self.handler = handler
        self.transport: asyncio.DatagramTransport | None = None
        self.peers: dict[int, Peer] = {}
        self.by_addr: dict[tuple[str, int], int] = {}
        self.n = 0
        self._noted: dict[str, float] = {}
        self._buckets: OrderedDict[str, list[float]] = OrderedDict()
        self._near = Budget(NEAR_RATE, NEAR_BURST)
        self._far = Budget(FAR_RATE, FAR_BURST)
        self._tried: OrderedDict[tuple[str, int], Tried] = OrderedDict()
        self._index: tuple[float, list[Peer], dict[str, list[Peer]]] | None = None

    def connection_made(self, transport) -> None:
        self.transport = transport

    def error_received(self, exc) -> None:
        self.log("-", f"UDP station : {exc}")

    def datagram_received(self, data: bytes, addr) -> None:
        self.n += 1
        addr = (addr[0], addr[1])
        peer_s = f"{addr[0]}:{addr[1]}"
        if not data:
            return
        if len(data) > MAX_DATAGRAM:
            self._note(peer_s, "taille", f"UDP station : datagramme de {len(data)} o : ignoré")
            return
        if addr not in self.by_addr and not self._named(data) and not self._allow(addr[0]):
            self._note(addr[0], f"debit-{addr[0]}", f"UDP station : trop de datagrammes de {addr[0]} sans canal : ignorés")
            return
        try:
            if data[0] == REGISTER:
                self._on_register(data, addr, peer_s)
            elif data[0] == FRAME:
                self._on_frame(bytes(data[1:]), addr, peer_s)
            elif data[:4] == PIA_MAGIC:
                self._note(peer_s, "pia-direct", f"paquet PIA direct ({len(data)} o) adressé à la station : ignoré")
            else:
                self._note(peer_s, f"inconnu-{data[0]:02x}", f"datagramme inconnu 0x{data[0]:02x} ({len(data)} o) : ignoré")
        except Exception as exc:
            self.log(peer_s, f"UDP station : erreur sur 0x{data[0]:02x} ({len(data)} o) : {type(exc).__name__}: {exc}")

    def _on_register(self, data: bytes, addr, peer_s: str) -> None:
        reg = parse_register(data)
        if reg is None:
            self._note(peer_s, "0x03-ko", f"0x03 mal formé ({len(data)} o)")
            return
        current = self.peers.get(reg.uid)
        peer = self._channel(reg.uid, reg.pub, peer_s)
        if peer is None or (peer.addr == addr and not self._flow(peer, len(data), peer_s)):
            return
        elsewhere = peer.addr != addr
        if elsewhere and not peer.refused.open(time.monotonic()):
            self._note(peer_s, f"refus-{reg.uid:#x}", f"UDP station 0x03 UID={reg.uid:#x} : trop de trames refusées, ignoré")
            return
        plain = peer.ctx.decrypt(reg.frame, check_time=False)
        if plain is None:
            if elsewhere:
                peer.refused.spend(1)
            self.log(peer_s, f"UDP station 0x03 UID={reg.uid:#x} : trame refusée ({peer.ctx.last_error})")
            return
        if (elsewhere and not self._flow(peer, len(data), peer_s)) or not self._fresh(peer, reg.frame, peer_s):
            return
        if peer is not current:
            self._install(peer)
        first = not peer.live()
        moved = peer.addr != addr
        peer.sid2 = reg.sid2
        self._bind(peer, addr)
        if first or moved:
            self.log(peer_s, f"UDP station : UID={reg.uid:#x} enregistré"
                             + (" (nouveau port)" if moved and not first else "")
                             + f" sid2={reg.sid2} v{reg.version}")
        self._dispatch(peer, plain, peer_s)

    def _on_frame(self, payload: bytes, addr, peer_s: str) -> None:
        peer = self.peers.get(self.by_addr.get(addr, -1))
        if peer is not None and not self._flow(peer, len(payload), peer_s):
            return
        plain = peer.ctx.decrypt(payload, check_time=False) if peer is not None else None
        if plain is None:
            peer, plain = self._identify(payload, addr, peer)
            if peer is None:
                self._note(peer_s, "0x02-inconnu", f"trame 0x02 ({len(payload)} o) d'un émetteur inconnu : ignorée")
                return
            if not self._flow(peer, len(payload), peer_s) or not self._fresh(peer, payload, peer_s):
                return
            self.log(peer_s, f"UDP station : UID={peer.uid:#x} reconnu à sa clé (nouvel endpoint)")
        elif not self._fresh(peer, payload, peer_s):
            return
        self._bind(peer, addr)
        self._dispatch(peer, plain, peer_s)

    def _flow(self, peer: Peer, size: int, peer_s: str) -> bool:
        now = time.monotonic()
        if not peer.packets.open(now) or not peer.volume.open(now):
            self._note(peer_s, f"flux-{peer.uid:#x}", f"UDP station : UID={peer.uid:#x} dépasse son débit : datagrammes ignorés")
            return False
        peer.packets.spend(1)
        peer.volume.spend(size)
        return True

    def _fresh(self, peer: Peer, payload: bytes, peer_s: str) -> bool:
        ts = unpack_payload(payload)[1]
        if abs(ts - now_us()) > WINDOW_US or not peer.replay.accept(ts, peer.live()):
            self._note(peer_s, f"rejeu-{peer.uid:#x}", f"UDP station : trame rejouée ou hors horloge de UID={peer.uid:#x} : ignorée")
            return False
        return True

    def _identify(self, payload: bytes, addr, bound: Peer | None = None) -> tuple[Peer | None, bytes | None]:
        parts = unpack_payload(payload)
        if parts is None:
            return None, None
        _, ts, ct = parts
        now = time.monotonic()
        order, by_ip = self._candidates(now)
        tried = self._tried.get(addr)
        if tried is not None and tried.until <= now:
            del self._tried[addr]
            tried = None
        if tried is not None and tried.order is order:
            return None, None
        for budget, peers in ((self._near, by_ip.get(addr[0], ())), (self._far, order)):
            for peer in peers:
                if peer is bound or (tried is not None and peer.pub in tried.pubs):
                    continue
                if not budget.open(now):
                    if budget is self._near:
                        break
                    self._note("-", "budget", "UDP station : budget de recherche d'émetteurs épuisé")
                    return None, None
                if tried is None:
                    tried = self._remember(addr, now)
                tried.pubs.add(peer.pub)
                plain = self._try(peer, payload, ts, ct, budget)
                if plain is not None:
                    self._tried.pop(addr, None)
                    return peer, plain
        if tried is not None:
            tried.order = order
        return None, None

    def _try(self, peer: Peer, payload: bytes, ts: int, ct: bytes, budget: Budget) -> bytes | None:
        if ct and rocca_head(peer.ctx.key, peer.ctx.nonce(ts), ct)[1:1 + len(peer.sid)] != peer.sid:
            budget.spend(HEAD_COST)
            return None
        plain = peer.ctx.decrypt(payload, check_time=False)
        if plain is None:
            budget.spend(TAG_COST + len(ct))
        return plain

    def _candidates(self, now: float) -> tuple[list[Peer], dict[str, list[Peer]]]:
        if self._index is None or now - self._index[0] > INDEX_S:
            ranked = []
            for peer in self.peers.values():
                silence = now - max(peer.last_rx, peer.seen)
                if silence <= FORGET_S:
                    talking = peer.addr is not None and now - peer.last_rx < TALKING_S
                    ranked.append((talking, silence, peer))
            ranked.sort(key=lambda r: r[:2])
            order = [peer for _, _, peer in ranked]
            by_ip: dict[str, list[Peer]] = {}
            for peer in order:
                for ip in peer.ips:
                    by_ip.setdefault(ip, []).append(peer)
            self._index = (now, order, by_ip)
        return self._index[1], self._index[2]

    def _remember(self, addr, now: float) -> Tried:
        while self._tried:
            oldest = next(iter(self._tried.values()))
            if oldest.until > now and len(self._tried) < MAX_TRIED:
                break
            self._tried.popitem(last=False)
        tried = self._tried[addr] = Tried(now + TRIED_S)
        return tried

    def _dispatch(self, peer: Peer, plain: bytes, peer_s: str) -> None:
        peer.rx += 1
        if not plain:
            self._send_plain(peer, b"")
            return
        try:
            name, sid, vals, rest = mmf.decode(plain, mmf.CS)
        except ValueError as exc:
            self.log(peer_s, f"UDP station UID={peer.uid:#x} : mmf illisible ({exc}) : {plain[:48].hex()}")
            return
        if sid != peer.uid:
            self.log(peer_s, f"UDP station : SID {sid:#x} ≠ UID {peer.uid:#x} du canal (on garde l'UID)")
        if rest:
            self.log(peer_s, f"UDP station : {name} avec {len(rest)} o en trop : {rest[:32].hex()}")
        peer.counts[name] = peer.counts.get(name, 0) + 1
        if name != "cs_send" or peer.counts[name] <= 3 or peer.counts[name] % 500 == 0:
            self.log(peer_s, f"UDP <- {name} UID={peer.uid:#x} {_brief(name, vals)}"
                             + (f" (n°{peer.counts[name]})" if name == "cs_send" else ""))
        if name == "cs_ufinish":
            self.drop(peer.uid, "cs_ufinish")
        if self.handler is not None:
            self.handler(peer.uid, name, vals)

    def prepare(self, uid: int, pub: bytes, ip: str = "") -> None:
        peer = self._peer(uid, pub, "-")
        if peer is not None:
            peer.seen = time.monotonic()
            peer.seen_at(ip)
            self._index = None

    def _peer(self, uid: int, pub: bytes, peer_s: str) -> Peer | None:
        peer = self._channel(uid, pub, peer_s)
        if peer is not None and self.peers.get(uid) is not peer:
            self._install(peer)
        return peer

    def _install(self, peer: Peer) -> None:
        old = self.peers.get(peer.uid)
        if old is not None and old.addr is not None and self.by_addr.get(old.addr) == peer.uid:
            del self.by_addr[old.addr]
        self.peers[peer.uid] = peer
        self._index = None

    def _channel(self, uid: int, pub: bytes, peer_s: str) -> Peer | None:
        peer = self.peers.get(uid)
        if peer is not None and peer.pub == pub:
            return peer
        entry = self.keys.entry(pub, uid.to_bytes(8, "little").hex())
        if entry is None:
            self._note(peer_s, f"cle-{pub.hex()}", f"UDP station : clé inconnue, expirée ou d'un autre joueur (pub {pub.hex()}, UID {uid:#x})")
            return None
        if peer is not None and peer.live() and entry["created"] < peer.created:
            self._note(peer_s, f"vieille-{uid:#x}", f"UDP station : UID {uid:#x} parle avec une clé plus récente que {pub.hex()} : ignoré")
            return None
        try:
            ctx = IzumoCrypt.for_station(bytes.fromhex(entry["key"])[:32], uid, pub, is_server=True)
        except ValueError as exc:
            self.log(peer_s, f"UDP station : dérivation impossible ({exc})")
            return None
        new = Peer(uid, pub, ctx, created=entry["created"])
        if peer is not None:
            new.refused, new.packets, new.volume = peer.refused, peer.packets, peer.volume
        return new

    def _named(self, data: bytes) -> bool:
        if data[0] != REGISTER:
            return False
        peer = self.peers.get(int.from_bytes(data[1:9], "little"))
        return peer is not None and peer.pub == data[9:21]

    def _allow(self, ip: str) -> bool:
        now = time.monotonic()
        bucket = self._buckets.get(ip)
        if bucket is None:
            if len(self._buckets) >= MAX_BUCKETS:
                self._buckets.popitem(last=False)
            bucket = self._buckets[ip] = [UNKNOWN_BURST, now]
        else:
            self._buckets.move_to_end(ip)
        tokens = min(UNKNOWN_BURST, bucket[0] + (now - bucket[1]) * UNKNOWN_RATE)
        bucket[1] = now
        if tokens < 1.0:
            bucket[0] = tokens
            return False
        bucket[0] = tokens - 1.0
        return True

    def _bind(self, peer: Peer, addr) -> None:
        if peer.addr != addr:
            if peer.addr is not None and self.by_addr.get(peer.addr) == peer.uid:
                del self.by_addr[peer.addr]
            peer.addr = addr
            peer.seen_at(addr[0])
            self._index = None
        self.by_addr[addr] = peer.uid
        peer.last_rx = time.monotonic()

    def drop(self, uid: int, why: str = "") -> None:
        peer = self.peers.get(uid)
        if peer is None:
            return
        if peer.addr is not None and self.by_addr.get(peer.addr) == uid:
            del self.by_addr[peer.addr]
        peer.addr = None
        self._index = None
        self.log("-", f"UDP station : canal de UID={uid:#x} fermé ({why}), reçus={peer.rx} émis={peer.tx}")

    def purge(self, now: float) -> None:
        for uid in [uid for uid, p in self.peers.items() if now - max(p.last_rx, p.seen) > PURGE_S]:
            peer = self.peers.pop(uid)
            if peer.addr is not None and self.by_addr.get(peer.addr) == uid:
                del self.by_addr[peer.addr]
            self._index = None

    def live(self, uid: int) -> bool:
        peer = self.peers.get(uid)
        return peer is not None and peer.live()

    def send(self, uid: int, name: str, **fields) -> bool:
        peer = self.peers.get(uid)
        if peer is None or not peer.live() or self.transport is None:
            return False
        self._send_plain(peer, mmf.encode(name, uid, **fields))
        if name != "sc_send" or peer.tx <= 3 or peer.tx % 500 == 0:
            self.log(f"{peer.addr[0]}:{peer.addr[1]}", f"UDP -> {name} UID={uid:#x} {_brief(name, fields)}")
        return True

    def _send_plain(self, peer: Peer, plain: bytes) -> None:
        if self.transport is None or peer.addr is None:
            return
        self.transport.sendto(bytes([FRAME]) + peer.ctx.encrypt(plain), peer.addr)
        peer.tx += 1

    def _note(self, peer_s: str, kind: str, msg: str) -> None:
        now = time.monotonic()
        if now - self._noted.get(kind, -1e9) >= 10:
            if len(self._noted) >= MAX_NOTED:
                self._noted = {k: t for k, t in self._noted.items() if now - t < 10}
                if len(self._noted) >= MAX_NOTED:
                    return
            self._noted[kind] = now
            self.log(peer_s, msg)

def _brief(name: str, vals: dict) -> str:
    if name in ("cs_send", "sc_send"):
        data = vals.get("data", b"")
        data = mmf.raw(data)
        who = f"to={[hex(t) for t in vals['to']]}" if "to" in vals else f"sender={vals.get('sender', 0):#x}"
        return f"{who} data={len(data)} o {data[:24].hex()}"
    text = " ".join(f"{k}={v!r}" for k, v in vals.items())
    return text if len(text) <= 300 else text[:300] + "…"
