"""실시간 게임 방 (오목·오셀로·그림 맞추기·점 잇기·알까기·증목·숫자 야구) — mj-relay 데몬 안에서 함께 돈다.

방 하나 = 링크(token)를 가진 사람들. 처음 앉은 사람이 플레이어, 나머지는 구경꾼.
판은 서버가 들고 규칙도 서버가 판단한다 (차례·빈 칸·승패) → 브라우저는 보여 주기만.
게임 종류마다 규칙 클래스(OmokLogic 등)를 두고, 방·연결·채팅·다시 접속은 공통.

제어 API (127.0.0.1 + X-Relay-Key, Django 가 호출)
  POST   /games            방 만들기 {kind, title, owner_id, owner, public}
  GET    /games            목록
  GET    /games/{id}       상세
  DELETE /games/{id}       닫기
WebSocket
  /relay/ws/game/{id}?token=<방 토큰>&pid=<브라우저가 만든 내 열쇠>&name=<닉네임>
  pid 가 같으면 잠깐 끊겼다 다시 들어와도 자리를 그대로 돌려받음
"""

import asyncio
import hmac
import json
import logging
import math
import secrets
import time
from dataclasses import dataclass, field

from aiohttp import WSMsgType, web

try:
	from catch_words import ALL as CATCH_WORDS  # systemd 에서 relay/ 폴더 기준으로 실행
	from mj_augomok import AugOmokLogic
	from mj_baseball import BaseballLogic
	from mj_battleship import BattleshipLogic
	from mj_fishing import FishingLogic
	from mj_hideseek import HideSeekLogic
	from mj_magu import MaguLogic
	from mj_shell import ShellLogic
except ImportError:
	from relay.catch_words import ALL as CATCH_WORDS
	from relay.mj_augomok import AugOmokLogic
	from relay.mj_baseball import BaseballLogic
	from relay.mj_battleship import BattleshipLogic
	from relay.mj_fishing import FishingLogic
	from relay.mj_hideseek import HideSeekLogic
	from relay.mj_magu import MaguLogic
	from relay.mj_shell import ShellLogic

TICK = 0.25  # 틱 주기(초) — 낚시처럼 타이밍이 있는 게임 때문에 촘촘히
log = logging.getLogger("mj-relay.game")

MAX_ROOMS = 30
ROOM_TTL = 6 * 60 * 60        # 방 최대 수명
IDLE_CLOSE = 30 * 60          # 아무도 없이 이만큼 지나면 닫음
SEAT_GRACE = 90               # 끊긴 플레이어 자리를 이만큼 기다려 줌
MAX_PEERS = 30
MAX_MSG = 16 * 1024
CHAT_MAX_CHARS = 200
CHAT_HISTORY = 40
CHAT_MIN_INTERVAL = 0.6


def _clean_name(raw, fallback):
	name = " ".join(str(raw or "").split())[:16]
	return name or fallback


@dataclass
class Peer:
	pid: str
	ws: web.WebSocketResponse
	name: str
	last_chat: float = 0.0


# ── 오목 ──────────────────────────────────

class OmokLogic:
	"""15×15, 흑 먼저, 다섯 개 이상 이으면 승리(자유룰). 판 b[y*15+x] = '.', 'b', 'w'."""

	kind = "omok"
	SIZE = 15
	SEATS = ("black", "white")

	def __init__(self):
		self.seats = {"black": None, "white": None}  # pid
		self.names = {"black": "", "white": ""}
		self.reset()
		self.wins = {"black": 0, "white": 0}

	def reset(self):
		self.board = ["."] * (self.SIZE * self.SIZE)
		self.moves = []  # [(x, y, color)]
		self.turn = "black"
		self.status = "waiting"  # waiting / playing / over
		self.winner = None
		self.win_line = []
		self.reason = ""
		self.undo_from = None

	def seat_of(self, pid):
		return next((s for s, p in self.seats.items() if p == pid), None)

	def _start_if_ready(self):
		if self.status == "waiting" and all(self.seats.values()):
			self.status = "playing"

	def _five(self, x, y, c):
		for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
			line = [(x, y)]
			for sign in (1, -1):
				nx, ny = x + dx * sign, y + dy * sign
				while 0 <= nx < self.SIZE and 0 <= ny < self.SIZE and self.board[ny * self.SIZE + nx] == c:
					line.append((nx, ny))
					nx, ny = nx + dx * sign, ny + dy * sign
			if len(line) >= 5:
				return sorted(line)
		return None

	def on_message(self, room, peer, data):
		"""처리 결과로 (방 전체에 상태를 다시 보낼지, 이 사람에게만 보낼 오류) 를 돌려줌."""
		kind = data.get("type")
		seat = self.seat_of(peer.pid)
		if kind == "sit":
			want = data.get("seat")
			if seat:
				return False, "이미 앉아 있어요."
			free = [s for s in self.SEATS if not self.seats[s]]
			if want in self.SEATS and want in free:
				target = want
			elif want in (None, "any") and free:
				target = free[0]
			else:
				return False, "그 자리는 이미 찼어요."
			self.seats[target] = peer.pid
			self.names[target] = peer.name
			self._start_if_ready()
			room.notice(f"{peer.name} 님이 {'흑' if target == 'black' else '백'}으로 앉았어요.")
			return True, None
		if kind == "stand":
			if not seat:
				return False, None
			if self.status == "playing" and self.moves:
				return False, "대국 중에는 일어날 수 없어요. 기권하거나 끝난 뒤에 일어나세요."
			self.seats[seat] = None
			self.names[seat] = ""
			if self.status == "playing":
				self.status = "waiting"
			room.notice(f"{peer.name} 님이 자리에서 일어났어요.")
			return True, None
		if kind == "move":
			if self.status != "playing":
				return False, "아직 대국이 시작되지 않았어요."
			if seat != self.turn:
				return False, "내 차례가 아니에요." if seat else "구경 중이에요."
			try:
				x, y = int(data.get("x")), int(data.get("y"))
			except (TypeError, ValueError):
				return False, None
			if not (0 <= x < self.SIZE and 0 <= y < self.SIZE) or self.board[y * self.SIZE + x] != ".":
				return False, "거기에는 둘 수 없어요."
			c = seat[0]
			self.board[y * self.SIZE + x] = c
			self.moves.append((x, y, c))
			self.undo_from = None
			line = self._five(x, y, c)
			if line:
				self._finish(seat, f"{self.names[seat]} 님이 오목을 완성했어요!", line)
			elif "." not in self.board:
				self._finish(None, "판이 가득 찼어요. 무승부!")
			else:
				self.turn = "white" if seat == "black" else "black"
			return True, None
		if kind == "resign":
			if self.status != "playing" or not seat:
				return False, None
			other = "white" if seat == "black" else "black"
			self._finish(other, f"{self.names[seat]} 님이 기권했어요.")
			return True, None
		if kind == "undo-req":
			# 방금 내가 둔 수를 물러 달라고 요청 → 상대가 받아 줘야 함
			if self.status != "playing" or not seat or not self.moves or self.moves[-1][2] != seat[0]:
				return False, "방금 내가 둔 수만 무를 수 있어요."
			self.undo_from = seat
			room.notice(f"{peer.name} 님이 한 수 무르기를 부탁했어요.")
			return True, None
		if kind in ("undo-ok", "undo-no"):
			if not self.undo_from or not seat or seat == self.undo_from:
				return False, None
			if kind == "undo-ok":
				x, y, c = self.moves.pop()
				self.board[y * self.SIZE + x] = "."
				self.turn = self.undo_from
				room.notice("한 수 물렀어요.")
			else:
				room.notice("무르기를 거절했어요.")
			self.undo_from = None
			return True, None
		if kind == "rematch":
			if self.status != "over" or not seat:
				return False, None
			# 흑·백을 바꿔서 새 판
			self.seats = {"black": self.seats["white"], "white": self.seats["black"]}
			self.names = {"black": self.names["white"], "white": self.names["black"]}
			self.wins = {"black": self.wins["white"], "white": self.wins["black"]}
			self.reset()
			self._start_if_ready()
			room.notice("흑·백을 바꿔서 새 판을 시작해요.")
			return True, None
		return False, None

	def _finish(self, winner, reason, line=None):
		self.status = "over"
		self.winner = winner
		self.reason = reason
		self.win_line = line or []
		if winner:
			self.wins[winner] += 1

	def on_join(self, room, peer):
		seat = self.seat_of(peer.pid)
		if seat:
			self.names[seat] = peer.name

	def on_leave(self, room, pid):
		"""플레이어가 너무 오래 안 돌아오면 자리를 비움. 대국 중이면 상대 승."""
		seat = self.seat_of(pid)
		if not seat:
			return None
		name = self.names[seat]
		if self.status == "playing" and self.moves:
			other = "white" if seat == "black" else "black"
			self._finish(other, f"{name} 님이 나가서 대국이 끝났어요.")
		elif self.status == "playing":
			self.status = "waiting"
		self.seats[seat] = None
		self.names[seat] = ""
		return f"{name} 님의 자리가 비었어요."

	def snapshot(self, room, pid=None):
		return {
			"board": "".join(self.board),
			"size": self.SIZE,
			"turn": self.turn,
			"status": self.status,
			"winner": self.winner,
			"win_line": self.win_line,
			"reason": self.reason,
			"last": list(self.moves[-1][:2]) if self.moves else None,
			"move_count": len(self.moves),
			"undo_from": self.undo_from,
			"wins": self.wins,
			"seats": {s: {"name": self.names[s], "online": bool(p and p in room.peers)} if p else None for s, p in self.seats.items()},
		}


class OthelloLogic(OmokLogic):
	"""8×8 오셀로(리버시). 자리·기권·무르기·다시 하기는 오목과 같고, 두는 규칙만 다름.

	상대 돌을 내 돌 사이에 끼우는 곳에만 둘 수 있고, 끼운 돌은 모두 뒤집힘.
	둘 곳이 없으면 자동으로 넘어가고, 둘 다 둘 곳이 없으면 끝나서 돌이 많은 쪽이 이김.
	"""

	kind = "othello"
	SIZE = 8
	DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))

	def reset(self):
		super().reset()
		n = self.SIZE
		for x, y, c in ((3, 3, "w"), (4, 4, "w"), (3, 4, "b"), (4, 3, "b")):
			self.board[y * n + x] = c
		self.history = []  # 수마다 두기 전 (판, 차례) — 무르기용
		self.flipped = []
		self.passed = ""  # 방금 넘어간 쪽

	def flips(self, x, y, c, board=None):
		board = board or self.board
		n = self.SIZE
		if board[y * n + x] != ".":
			return []
		other = "w" if c == "b" else "b"
		out = []
		for dx, dy in self.DIRS:
			run = []
			nx, ny = x + dx, y + dy
			while 0 <= nx < n and 0 <= ny < n and board[ny * n + nx] == other:
				run.append((nx, ny))
				nx, ny = nx + dx, ny + dy
			if run and 0 <= nx < n and 0 <= ny < n and board[ny * n + nx] == c:
				out += run
		return out

	def legal(self, c):
		n = self.SIZE
		return [(x, y) for y in range(n) for x in range(n) if self.flips(x, y, c)]

	def counts(self):
		return {"black": self.board.count("b"), "white": self.board.count("w")}

	def on_message(self, room, peer, data):
		kind = data.get("type")
		seat = self.seat_of(peer.pid)
		if kind == "move":
			if self.status != "playing":
				return False, "아직 대국이 시작되지 않았어요."
			if seat != self.turn:
				return False, "내 차례가 아니에요." if seat else "구경 중이에요."
			try:
				x, y = int(data.get("x")), int(data.get("y"))
			except (TypeError, ValueError):
				return False, None
			n = self.SIZE
			c = seat[0]
			got = self.flips(x, y, c) if 0 <= x < n and 0 <= y < n else []
			if not got:
				return False, "상대 돌을 끼워서 뒤집을 수 있는 곳에만 둘 수 있어요."
			self.history.append((self.board[:], self.turn))
			self.board[y * n + x] = c
			for fx, fy in got:
				self.board[fy * n + fx] = c
			self.moves.append((x, y, c))
			self.flipped = [list(p) for p in got]
			self.undo_from = None
			self.passed = ""
			other = "white" if seat == "black" else "black"
			if self.legal(other[0]):
				self.turn = other
			elif self.legal(c):
				self.passed = other
				room.notice(f"{self.names[other]} 님은 둘 곳이 없어서 한 번 쉬어요.")
			else:
				cnt = self.counts()
				if cnt["black"] == cnt["white"]:
					self._finish(None, f"{cnt['black']} 대 {cnt['white']}, 무승부!")
				else:
					win = "black" if cnt["black"] > cnt["white"] else "white"
					lose = "white" if win == "black" else "black"
					self._finish(win, f"{self.names[win]} 님 승리! {cnt[win]} 대 {cnt[lose]}")
			return True, None
		if kind == "undo-ok":
			if not self.undo_from or not seat or seat == self.undo_from or not self.history:
				return False, None
			self.board, _ = self.history.pop()
			self.moves.pop()
			self.turn = self.undo_from
			self.flipped = []
			self.passed = ""
			self.undo_from = None
			room.notice("한 수 물렀어요.")
			return True, None
		return super().on_message(room, peer, data)

	def snapshot(self, room, pid=None):
		data = super().snapshot(room, pid)
		data["counts"] = self.counts()
		data["flipped"] = self.flipped
		data["passed"] = self.passed
		data["legal"] = [list(p) for p in self.legal(self.turn[0])] if self.status == "playing" else []
		return data


# ── 그림 맞추기 ─────────────────────────────

def _norm(text):
	return "".join(str(text).split()).lower()


def _edit1(a, b):
	"""두 글자열이 한 글자만 다른지 (바꾸기·넣기·빼기)."""
	if a == b or abs(len(a) - len(b)) > 1:
		return False
	if len(a) == len(b):
		return sum(x != y for x, y in zip(a, b)) == 1
	if len(a) > len(b):
		a, b = b, a
	return any(a == b[:i] + b[i + 1:] for i in range(len(b)))


class CatchLogic:
	"""한 명이 제시어를 그리고 나머지가 채팅으로 맞히는 게임. 판·점수·시간은 서버가 관리."""

	kind = "catchmind"
	MAX_PLAYERS = 10
	CHOOSE_SECONDS = 12
	REVEAL_SECONDS = 5
	TURN_CHOICES = (40, 60, 80, 100, 120)
	COLORS = ("#111111", "#ffffff", "#ef4444", "#f97316", "#facc15", "#22c55e", "#3b82f6", "#8b5cf6", "#ec4899", "#8b5a2b", "#9ca3af")
	WIDTHS = (3, 7, 14, 28)
	MAX_POINTS = 40_000  # 한 차례에 그릴 수 있는 점 수 (서버 메모리·전송 보호)

	def __init__(self, words=None, rng=None):
		import random as _random
		self.rng = rng or _random.Random()
		self.words = list(words or CATCH_WORDS)
		self.players = {}  # pid → {name, score, guessed, gained}
		self.order = []
		self.host = None
		self.rounds = 2
		self.turn_time = 80
		self.status = "lobby"  # lobby / choosing / drawing / reveal / end
		self.round = 0
		self.drawer_idx = -1
		self.drawer = None
		self.options = []
		self.word = None
		self.deadline = 0.0
		self.started = 0.0
		self.strokes = []
		self.points = 0
		self.hints = []
		self.used = set()
		self.last_word = None
		self.seats = {}  # 방 목록의 '빈 자리' 계산용 (그림 맞추기는 자리 개념 없음)

	# 공통 훅
	def seat_of(self, pid):
		if pid not in self.players:
			return None
		return "drawer" if pid == self.drawer else "player"

	def on_join(self, room, peer):
		p = self.players.get(peer.pid)
		if p:
			p["name"] = peer.name
		elif len(self.players) < self.MAX_PLAYERS:
			self.players[peer.pid] = {"name": peer.name, "score": 0, "guessed": False, "gained": 0}
			self.order.append(peer.pid)
			if not self.host:
				self.host = peer.pid
		# 지금까지 그린 그림을 새로 들어온 사람에게
		room.emit({"type": "sync", "strokes": self.strokes}, to=peer.pid)

	def on_leave(self, room, pid):
		p = self.players.pop(pid, None)
		if not p:
			return None
		idx = self.order.index(pid)
		self.order.remove(pid)
		if idx <= self.drawer_idx:
			self.drawer_idx -= 1  # 순서가 앞으로 당겨짐
		if self.host == pid:
			self.host = self.order[0] if self.order else None
		if len(self.players) < 2 and self.status in ("choosing", "drawing", "reveal"):
			self.status = "lobby"
			self.drawer = None
			room.notice("사람이 부족해서 게임을 멈췄어요.")
		elif pid == self.drawer and self.status in ("choosing", "drawing"):
			self._reveal(room, time.time(), f"그리던 {p['name']} 님이 나갔어요.")
		return f"{p['name']} 님이 게임에서 빠졌어요."

	# 진행
	def _start(self, room, now):
		for p in self.players.values():
			p.update(score=0, guessed=False, gained=0)
		self.round, self.drawer_idx, self.used = 1, -1, set()
		room.notice(f"게임 시작! {self.rounds}바퀴, 한 사람 {self.turn_time}초.")
		self._next_turn(room, now)

	def _next_turn(self, room, now):
		self.drawer_idx += 1
		if self.drawer_idx >= len(self.order):
			self.round += 1
			self.drawer_idx = 0
		if self.round > self.rounds or not self.order:
			self.status = "end"
			self.drawer = None
			ranking = sorted(self.players.values(), key=lambda p: -p["score"])
			if ranking:
				room.notice(f"🏆 게임 끝! 1등은 {ranking[0]['name']} 님 ({ranking[0]['score']}점)")
			return
		self.drawer = self.order[self.drawer_idx]
		pool = [w for w in self.words if w not in self.used] or self.words
		self.options = self.rng.sample(pool, min(3, len(pool)))
		self.word, self.hints, self.strokes, self.points = None, [], [], 0
		for p in self.players.values():
			p.update(guessed=False, gained=0)
		self.status = "choosing"
		self.deadline = now + self.CHOOSE_SECONDS
		room.emit({"type": "clear"})

	def _choose(self, room, now, word):
		self.word = word
		self.used.add(word)
		self.options = []
		self.status = "drawing"
		self.started = now
		self.deadline = now + self.turn_time
		room.notice(f"✏️ {self.players[self.drawer]['name']} 님이 그리기 시작했어요. ({len(word)}글자)")

	def _reveal(self, room, now, reason=""):
		self.status = "reveal"
		self.deadline = now + self.REVEAL_SECONDS
		self.last_word = self.word
		if self.word:
			room.notice(f"{reason + ' ' if reason else ''}정답은 '{self.word}' 였어요.")

	def tick(self, room, now):
		if self.status == "choosing" and now >= self.deadline:
			self._choose(room, now, self.options[0] if self.options else self.rng.choice(self.words))
			return True
		if self.status == "drawing":
			if now >= self.deadline:
				self._reveal(room, now, "⏰ 시간 끝!")
				return True
			# 시간이 반·4분의 3 지나면 글자 하나씩 알려 줌
			passed = (now - self.started) / self.turn_time
			want = (passed >= 0.5) + (passed >= 0.75 and len(self.word) >= 3)
			if len(self.hints) < want:
				hidden = [i for i, ch in enumerate(self.word) if i not in self.hints and not ch.isspace()]
				if len(hidden) > 1:
					self.hints.append(self.rng.choice(hidden))
					return True
			return False
		if self.status == "reveal" and now >= self.deadline:
			self._next_turn(room, now)
			return True
		return False

	def on_chat(self, room, peer, text):
		"""(채팅을 대신 처리했는지, 상태가 바뀌었는지)."""
		if self.status != "drawing" or not self.word:
			return False, False
		guess, answer = _norm(text), _norm(self.word)
		p = self.players.get(peer.pid)
		if peer.pid == self.drawer or (p and p["guessed"]):
			if answer in guess:
				room.emit({"type": "error", "text": "정답이 들어간 말은 보낼 수 없어요."}, to=peer.pid)
				return True, False
			return False, False
		if not p:
			return False, False  # 구경꾼은 그냥 채팅
		if guess == answer:
			now = time.time()
			left = max(0.0, (self.deadline - now) / self.turn_time)
			order = sum(1 for q in self.players.values() if q["guessed"])
			gained = max(20, round(40 + 60 * left) - order * 5)
			p.update(score=p["score"] + gained, guessed=True, gained=gained)
			drawer = self.players.get(self.drawer)
			if drawer:
				drawer["score"] += 20
				drawer["gained"] += 20
			room.notice(f"🎉 {p['name']} 님 정답! (+{gained})")
			if all(q["guessed"] for pid, q in self.players.items() if pid != self.drawer):
				self._reveal(room, now, "모두 맞혔어요!")
			return True, True
		if len(answer) >= 2 and _edit1(guess, answer):
			room.emit({"type": "close", "text": f"'{text}' 거의 맞았어요!"}, to=peer.pid)
		return False, False

	def on_message(self, room, peer, data):
		kind = data.get("type")
		now = time.time()
		is_host = peer.pid == self.host
		if kind == "draw":
			if peer.pid != self.drawer or self.status != "drawing":
				return False, None
			try:
				sid, w = int(data.get("id")), int(data.get("w"))
				pts = [[max(0, min(1000, int(x))), max(0, min(750, int(y)))] for x, y in (data.get("p") or [])[:200]]
			except (TypeError, ValueError):
				return False, None
			color = data.get("c")
			if color not in self.COLORS or w not in self.WIDTHS or not pts or self.points + len(pts) > self.MAX_POINTS:
				return False, None
			self.points += len(pts)
			if self.strokes and self.strokes[-1]["id"] == sid:
				self.strokes[-1]["p"].extend(pts)
			else:
				self.strokes.append({"id": sid, "c": color, "w": w, "p": pts})
			room.emit({"type": "draw", "id": sid, "c": color, "w": w, "p": pts}, exclude=peer.pid)
			return False, None
		if kind in ("undo", "clear"):
			if peer.pid != self.drawer or self.status != "drawing":
				return False, None
			if kind == "undo" and self.strokes:
				self.strokes.pop()
			elif kind == "clear":
				self.strokes = []
			room.emit({"type": kind}, exclude=peer.pid)
			return False, None
		if kind == "choose":
			if peer.pid != self.drawer or self.status != "choosing":
				return False, None
			try:
				word = self.options[int(data.get("i"))]
			except (TypeError, ValueError, IndexError):
				return False, None
			self._choose(room, now, word)
			return True, None
		if kind == "pass":  # 그리는 사람이 포기
			if peer.pid != self.drawer or self.status not in ("choosing", "drawing"):
				return False, None
			self._reveal(room, now, f"{peer.name} 님이 넘겼어요.")
			return True, None
		if kind == "settings":
			if not is_host or self.status not in ("lobby", "end"):
				return False, "방장만, 게임 시작 전에 바꿀 수 있어요."
			try:
				rounds, turn = int(data.get("rounds", self.rounds)), int(data.get("turn_time", self.turn_time))
			except (TypeError, ValueError):
				return False, None
			self.rounds = max(1, min(5, rounds))
			self.turn_time = turn if turn in self.TURN_CHOICES else self.turn_time
			return True, None
		if kind == "start":
			if not is_host:
				return False, "방장만 시작할 수 있어요."
			if self.status not in ("lobby", "end"):
				return False, None
			if len(self.players) < 2:
				return False, "두 명 이상 모여야 시작할 수 있어요."
			self._start(room, now)
			return True, None
		if kind == "skip" and is_host and self.status in ("choosing", "drawing"):
			self._reveal(room, now, "방장이 이번 차례를 넘겼어요.")
			return True, None
		return False, None

	def snapshot(self, room, pid=None):
		show_word = self.status in ("reveal", "end") or pid == self.drawer
		word = self.word if self.status != "reveal" else self.last_word
		mask = None
		if word and not show_word:
			mask = "".join(ch if (i in self.hints or ch.isspace()) else "○" for i, ch in enumerate(word))
		return {
			"status": self.status,
			"round": self.round,
			"rounds": self.rounds,
			"turn_time": self.turn_time,
			"left": max(0, round(self.deadline - time.time())) if self.status in ("choosing", "drawing", "reveal") else None,
			"word": word if show_word else None,
			"mask": mask,
			"options": self.options if pid == self.drawer and self.status == "choosing" else None,
			"drawer": self.players.get(self.drawer, {}).get("name"),
			"is_drawer": pid is not None and pid == self.drawer,
			"is_host": pid is not None and pid == self.host,
			"players": [{"name": self.players[q]["name"], "score": self.players[q]["score"], "guessed": self.players[q]["guessed"],
						 "gained": self.players[q]["gained"], "drawer": q == self.drawer, "host": q == self.host,
						 "online": q in room.peers, "me": q == pid} for q in self.order],
		}


# ── 점 잇기 땅따먹기 ─────────────────────────

class DotsLogic:
	"""점 잇기 땅따먹기 (Dots and Boxes). 2~4명(컴퓨터 포함), 칸 3×3·5×5·7×7.
	차례에 선 하나를 긋고, 네모의 마지막 변을 닫으면 그 칸을 먹고 한 번 더. 선이 다 그어지면 칸 많은 사람이 승리.
	선: h[y*n+x] (가로, y 0..n, x 0..n-1), v[y*(n+1)+x] (세로, y 0..n-1, x 0..n) — 값은 그은 사람 번호(0~3), 안 그었으면 -1.
	칸: boxes[y*n+x] = 먹은 사람 번호 또는 -1."""

	kind = "dots"
	SEATS = ("p1", "p2", "p3", "p4")
	SIZES = (3, 5, 7)
	BOT_DELAY = 0.8  # 컴퓨터가 두기 전 잠깐 (사람이 보고 따라올 수 있게)
	BOT_NAME = "🤖 컴퓨터"

	def __init__(self, rng=None):
		import random as _random
		self.rng = rng or _random.Random()
		self.seats = {s: None for s in self.SEATS}  # pid 또는 'bot:p2'
		self.names = {s: "" for s in self.SEATS}
		self.bots = set()
		self.wins = {s: 0 for s in self.SEATS}
		self.size = 5
		self.starter = 0
		self.reset()
		self.status = "waiting"

	def reset(self):
		n = self.size
		self.h = [-1] * ((n + 1) * n)
		self.v = [-1] * (n * (n + 1))
		self.boxes = [-1] * (n * n)
		self.status = "waiting"
		self.turn = None
		self.last = None
		self.last_boxes = []
		self.moves = 0
		self.reason = ""
		self.winners = []
		self.bot_due = 0.0

	# ── 판 계산 (컴퓨터 수 읽기에서도 쓰려고 배열을 받음) ──
	def _sides(self, h, v, bx, by):
		n = self.size
		return (h[by * n + bx] >= 0) + (h[(by + 1) * n + bx] >= 0) + (v[by * (n + 1) + bx] >= 0) + (v[by * (n + 1) + bx + 1] >= 0)

	def _adjacent(self, kind, x, y):
		n = self.size
		if kind == "h":
			return [(x, y - 1)] * (y > 0) + [(x, y)] * (y < n)
		return [(x - 1, y)] * (x > 0) + [(x, y)] * (x < n)

	def _free_lines(self, h=None, v=None):
		h, v, n = h or self.h, v or self.v, self.size
		out = [("h", i % n, i // n) for i, o in enumerate(h) if o < 0]
		out += [("v", i % (n + 1), i // (n + 1)) for i, o in enumerate(v) if o < 0]
		return out

	def _set(self, h, v, kind, x, y, who):
		n = self.size
		if kind == "h":
			h[y * n + x] = who
		else:
			v[y * (n + 1) + x] = who

	def _missing_side(self, h, v, bx, by):
		n = self.size
		if h[by * n + bx] < 0:
			return ("h", bx, by)
		if h[(by + 1) * n + bx] < 0:
			return ("h", bx, by + 1)
		if v[by * (n + 1) + bx] < 0:
			return ("v", bx, by)
		return ("v", bx + 1, by)

	def order(self):
		return [s for s in self.SEATS if self.seats[s]]

	def seat_of(self, pid):
		return next((s for s, p in self.seats.items() if p == pid and s not in self.bots), None)

	def scores(self):
		return {s: sum(1 for b in self.boxes if b == i) for i, s in enumerate(self.SEATS)}

	# ── 한 수 ──
	def _play(self, room, seat, kind, x, y):
		who = self.SEATS.index(seat)
		self._set(self.h, self.v, kind, x, y, who)
		self.moves += 1
		self.last = [kind, x, y]
		got = []
		for bx, by in self._adjacent(kind, x, y):
			if self.boxes[by * self.size + bx] < 0 and self._sides(self.h, self.v, bx, by) == 4:
				self.boxes[by * self.size + bx] = who
				got.append([bx, by])
		self.last_boxes = got
		if not self._free_lines():
			self._finish(room)
			return
		if not got:  # 칸을 못 먹으면 다음 사람, 먹으면 한 번 더
			seats = self.order()
			self.turn = seats[(seats.index(seat) + 1) % len(seats)]
		self._arm_bot()

	def _finish(self, room):
		self.status = "over"
		self.turn = None
		sc = self.scores()
		seats = self.order()
		best = max(sc[s] for s in seats)
		self.winners = [s for s in seats if sc[s] == best]
		if len(self.winners) == 1:
			w = self.winners[0]
			self.wins[w] += 1
			self.reason = f"{self.names[w]} 님이 {best}칸으로 이겼어요! (" + " · ".join(f"{self.names[s]} {sc[s]}" for s in seats) + ")"
		else:
			self.reason = "무승부! " + " · ".join(f"{self.names[s]} {sc[s]}" for s in seats)
		room.notice(f"🏁 {self.reason}")

	def _arm_bot(self):
		if self.status == "playing" and self.turn in self.bots:
			self.bot_due = time.time() + self.BOT_DELAY

	# ── 컴퓨터 ──
	def bot_line(self):
		"""1) 닫을 수 있는 칸이 있으면 먹고  2) 없으면 어느 칸에도 세 번째 변을 만들지 않는 선
		3) 그것도 없으면 상대가 이어서 먹을 칸 수가 가장 적은 선."""
		free = self._free_lines()
		take = [ln for ln in free if any(self._sides(self.h, self.v, bx, by) == 3 for bx, by in self._adjacent(*ln))]
		if take:
			return self.rng.choice(take)
		safe = [ln for ln in free if all(self._sides(self.h, self.v, bx, by) < 2 for bx, by in self._adjacent(*ln))]
		if safe:
			return self.rng.choice(safe)
		best, best_cost = [], None
		for ln in free:
			cost = self._giveaway(ln)
			if best_cost is None or cost < best_cost:
				best, best_cost = [ln], cost
			elif cost == best_cost:
				best.append(ln)
		return self.rng.choice(best)

	def _giveaway(self, line):
		"""이 선을 그으면 다음 사람이 줄줄이 먹을 수 있는 칸 수 (탐욕스럽게 끝까지 먹는다고 침)."""
		h, v, n = list(self.h), list(self.v), self.size
		self._set(h, v, *line, 9)
		taken = set()
		while True:
			box = next(((bx, by) for by in range(n) for bx in range(n) if (bx, by) not in taken and self._sides(h, v, bx, by) == 3), None)
			if box is None:
				return len(taken)
			self._set(h, v, *self._missing_side(h, v, *box), 9)
			for by in range(n):
				for bx in range(n):
					if (bx, by) not in taken and self.boxes[by * n + bx] < 0 and self._sides(h, v, bx, by) == 4:
						taken.add((bx, by))

	def tick(self, room, now):
		if self.status != "playing" or self.turn not in self.bots or now < self.bot_due:
			return False
		self._play(room, self.turn, *self.bot_line())
		return True

	# ── 메시지 ──
	def on_message(self, room, peer, data):
		kind = data.get("type")
		seat = self.seat_of(peer.pid)
		if kind == "sit":
			if seat:
				return False, "이미 앉아 있어요."
			if self.status == "playing":
				return False, "판이 진행 중이에요. 끝나면 앉을 수 있어요."
			free = [s for s in self.SEATS if not self.seats[s]]
			want = data.get("seat")
			target = want if want in free else (free[0] if free and want in (None, "any") else None)
			if not target:
				return False, "빈 자리가 없어요."
			self.seats[target], self.names[target] = peer.pid, peer.name
			room.notice(f"{peer.name} 님이 {self.SEATS.index(target) + 1}번 자리에 앉았어요.")
			return True, None
		if kind == "stand":
			if not seat:
				return False, None
			if self.status == "playing":
				return False, "판이 진행 중이에요. 그만하려면 '컴퓨터에게 맡기기'를 누르세요."
			self.seats[seat], self.names[seat] = None, ""
			room.notice(f"{peer.name} 님이 자리에서 일어났어요.")
			return True, None
		if kind == "add-bot":
			if not seat:
				return False, "먼저 자리에 앉으세요."
			if self.status == "playing":
				return False, "판이 끝나고 넣을 수 있어요."
			free = [s for s in self.SEATS if not self.seats[s]]
			if not free:
				return False, "빈 자리가 없어요."
			s = free[0]
			n = 1 + sum(1 for b in self.bots if self.names[b].startswith(self.BOT_NAME))
			self.seats[s], self.names[s] = f"bot:{s}", f"{self.BOT_NAME} {n}"
			self.bots.add(s)
			room.notice("🤖 컴퓨터가 들어왔어요.")
			return True, None
		if kind == "remove-bot":
			s = data.get("seat")
			if not seat or s not in self.bots or self.status == "playing":
				return False, None
			self.bots.discard(s)
			self.seats[s], self.names[s] = None, ""
			room.notice("🤖 컴퓨터가 나갔어요.")
			return True, None
		if kind == "size":
			try:
				size = int(data.get("size"))
			except (TypeError, ValueError):
				return False, None
			if not seat or self.status == "playing" or size not in self.SIZES:
				return False, None
			self.size = size
			self.reset()
			room.notice(f"판 크기를 {size}×{size} 칸으로 바꿨어요.")
			return True, None
		if kind in ("start", "rematch"):
			if not seat or self.status == "playing":
				return False, None
			seats = self.order()
			if len(seats) < 2:
				return False, "두 명 이상이어야 시작해요. 컴퓨터를 넣어도 돼요."
			self.reset()
			self.status = "playing"
			self.turn = seats[self.starter % len(seats)]
			self.starter += 1  # 다음 판은 다음 사람부터
			self._arm_bot()
			room.notice(f"{self.size}×{self.size} 판 시작! {self.names[self.turn]} 님부터예요.")
			return True, None
		if kind == "move":
			if self.status != "playing":
				return False, "아직 판이 시작되지 않았어요."
			if seat != self.turn:
				return False, "내 차례가 아니에요." if seat else "구경 중이에요."
			line = data.get("line")
			if not (isinstance(line, list) and len(line) == 3 and line[0] in ("h", "v")):
				return False, None
			try:
				k, x, y = line[0], int(line[1]), int(line[2])
			except (TypeError, ValueError):
				return False, None
			n = self.size
			ok_range = (0 <= x < n and 0 <= y <= n) if k == "h" else (0 <= x <= n and 0 <= y < n)
			if not ok_range or (k, x, y) not in self._free_lines():
				return False, "이미 그은 선이에요."
			self._play(room, seat, k, x, y)
			return True, None
		if kind == "resign":
			# 여럿이 하는 판이라 그만두면 컴퓨터가 이어서 둠
			if self.status != "playing" or not seat:
				return False, None
			self._to_bot(room, seat, f"{peer.name} 님 대신 컴퓨터가 이어서 둬요.")
			return True, None
		return False, None

	def _to_bot(self, room, seat, text):
		self.bots.add(seat)
		self.seats[seat] = f"bot:{seat}"
		self.names[seat] = f"🤖 {self.names[seat]}"[:16]
		room.notice(text)
		self._arm_bot()

	def on_join(self, room, peer):
		seat = self.seat_of(peer.pid)
		if seat:
			self.names[seat] = peer.name

	def on_leave(self, room, pid):
		seat = self.seat_of(pid)
		if not seat:
			return None
		name = self.names[seat]
		if self.status == "playing":
			self._to_bot(room, seat, f"{name} 님이 나가서 컴퓨터가 대신 둬요.")
			return None
		self.seats[seat], self.names[seat] = None, ""
		return f"{name} 님의 자리가 비었어요."

	def snapshot(self, room, pid=None):
		sc = self.scores()
		return {
			"size": self.size,
			"h": self.h,
			"v": self.v,
			"boxes": self.boxes,
			"status": self.status,
			"turn": self.turn,
			"last": self.last,
			"last_boxes": self.last_boxes,
			"move_count": self.moves,
			"reason": self.reason,
			"winners": self.winners,
			"seats": {s: ({"name": self.names[s], "bot": s in self.bots, "online": s in self.bots or p in room.peers,
						   "score": sc[s], "wins": self.wins[s]} if p else None) for s, p in self.seats.items()},
		}


# ── 알까기 ──────────────────────────────────

class AlkkagiLogic:
	"""알까기 1:1 (+ 컴퓨터). 판은 1000×1000, 돌 반지름 26. 차례에 내 돌 하나를 튕기면 서버가 물리 계산
	(마찰·부딪힘)을 끝까지 해서 장면(프레임)을 모두에게 보내고, 판 밖으로 나간 돌은 빠짐. 상대 돌을 다 내보내면 승리.
	스킬(한 판 3번, 종류마다 한 번): heavy 무거운 돌 · ice 빙판 · shield 방패 · bomb 폭탄 · curve 커브샷."""

	kind = "alkkagi"
	SEATS = ("black", "white")
	BOARD = 1000.0
	R = 26.0
	FRICTION = 420.0       # 속도가 1초에 줄어드는 양 (단위/초²)
	VMAX = 1500.0          # 가장 세게 튕긴 속도
	E = 0.92               # 부딪힘 반발 계수
	DT = 1 / 240
	FRAME_EVERY = 8        # 240Hz 계산 중 8번에 한 번 기록 → 30fps
	MAX_TIME = 8.0
	SKILLS = ("heavy", "ice", "shield", "bomb", "curve")
	SKILL_USES = 3
	BOT_DELAY = 1.0
	BOT_NAME = "🤖 컴퓨터"

	def __init__(self, rng=None):
		import random as _random
		self.rng = rng or _random.Random()
		self.seats = {"black": None, "white": None}
		self.names = {"black": "", "white": ""}
		self.bots = set()
		self.wins = {"black": 0, "white": 0}
		self.count = 8
		self.skills_on = True
		self.starter = "black"
		self.reset()

	def reset(self):
		self.stones = self._layout(self.count)
		self.status = "waiting"
		self.turn = None
		self.winner = None
		self.reason = ""
		self.shots = 0
		self.skill_left = {s: list(self.SKILLS) for s in self.SEATS}
		self.skill_used = {s: 0 for s in self.SEATS}
		self.shield = None      # 이 자리의 돌은 다음 상대 턴 동안 무거움
		self.busy_until = 0.0   # 장면이 다 재생될 때까지 다음 수를 받지 않음
		self.bot_due = 0.0
		self.last = None

	def _layout(self, count):
		B = self.BOARD
		xs = [B * (0.14 + 0.72 * i / max(1, count - 1)) for i in range(count)]
		stones = []
		for i, x in enumerate(xs):
			stones.append({"id": i, "owner": "black", "x": x, "y": B * 0.8})
			stones.append({"id": 100 + i, "owner": "white", "x": x, "y": B * 0.2})
		return stones

	def seat_of(self, pid):
		return next((s for s, p in self.seats.items() if p == pid and s not in self.bots), None)

	def other(self, seat):
		return "white" if seat == "black" else "black"

	def alive(self, seat):
		return [st for st in self.stones if st["owner"] == seat]

	# ── 물리 ──
	def simulate(self, stones, shooter_id, vx, vy, *, skill=None, curve=0, shield=None):
		"""stones 를 그 자리에서 움직임. 프레임 [[id, x, y], ...] 목록과 빠진 돌 id 목록을 돌려줌."""
		B, R, dt = self.BOARD, self.R, self.DT
		mu = self.FRICTION * (0.4 if skill == "ice" else 1.0)
		for st in stones:
			st["vx"] = st["vy"] = 0.0
			st["m"] = 3.0 if shield and st["owner"] == shield else 1.0
		shooter = next(st for st in stones if st["id"] == shooter_id)
		shooter["vx"], shooter["vy"] = vx, vy
		if skill == "heavy":
			shooter["m"] = 3.0
		speed0 = math.hypot(vx, vy) or 1.0
		lat = (-vy / speed0 * curve, vx / speed0 * curve)  # 커브: 처음 방향에 수직
		curving, bombed = skill == "curve" and curve != 0, skill != "bomb"
		frames, out, t, step = [], [], 0.0, 0
		live = list(stones)
		while t < self.MAX_TIME:
			moving = False
			for st in live:
				sp = math.hypot(st["vx"], st["vy"])
				if st is shooter and curving and sp > 0:
					st["vx"] += lat[0] * 520 * dt
					st["vy"] += lat[1] * 520 * dt
					sp = math.hypot(st["vx"], st["vy"])
				if sp > 0:
					dec = mu * dt
					if sp <= dec:
						st["vx"] = st["vy"] = 0.0
					else:
						k = (sp - dec) / sp
						st["vx"] *= k
						st["vy"] *= k
						moving = True
					st["x"] += st["vx"] * dt
					st["y"] += st["vy"] * dt
			# 부딪힘
			for i in range(len(live)):
				a = live[i]
				for j in range(i + 1, len(live)):
					b = live[j]
					dx, dy = b["x"] - a["x"], b["y"] - a["y"]
					d2 = dx * dx + dy * dy
					if d2 >= 4 * R * R or d2 == 0:
						continue
					d = math.sqrt(d2)
					nx, ny = dx / d, dy / d
					ia, ib = 1 / a["m"], 1 / b["m"]
					over = 2 * R - d
					a["x"] -= nx * over * ia / (ia + ib)
					a["y"] -= ny * over * ia / (ia + ib)
					b["x"] += nx * over * ib / (ia + ib)
					b["y"] += ny * over * ib / (ia + ib)
					vn = (a["vx"] - b["vx"]) * nx + (a["vy"] - b["vy"]) * ny
					if vn > 0:
						J = (1 + self.E) * vn / (ia + ib)
						a["vx"] -= J * ia * nx
						a["vy"] -= J * ia * ny
						b["vx"] += J * ib * nx
						b["vy"] += J * ib * ny
						moving = True
					if a is shooter or b is shooter:
						curving = False  # 부딪히면 커브 끝
						if not bombed:  # 폭탄: 처음 부딪힌 곳 주변을 사방으로
							bombed = True
							cx, cy = (a["x"] + b["x"]) / 2, (a["y"] + b["y"]) / 2
							for st in live:
								if st is shooter:
									continue
								ex, ey = st["x"] - cx, st["y"] - cy
								dist = math.hypot(ex, ey)
								if dist < 170:
									push = 700 * (1 - dist / 170) / st["m"]
									st["vx"] += (ex / (dist or 1)) * push
									st["vy"] += (ey / (dist or 1)) * push
			# 판 밖
			for st in list(live):
				if not (0 <= st["x"] <= B and 0 <= st["y"] <= B):
					live.remove(st)
					out.append(st["id"])
			if step % self.FRAME_EVERY == 0:
				frames.append([[st["id"], round(st["x"], 1), round(st["y"], 1)] for st in live])
			step += 1
			t += dt
			if not moving:
				break
		frames.append([[st["id"], round(st["x"], 1), round(st["y"], 1)] for st in live])
		stones[:] = [st for st in stones if st["id"] not in out]
		for st in stones:
			for k in ("vx", "vy", "m"):
				st.pop(k, None)
		return frames, out

	def _shoot(self, room, seat, stone_id, vx, vy, skill=None, curve=0):
		sp = math.hypot(vx, vy)
		if sp > self.VMAX:
			vx, vy = vx / sp * self.VMAX, vy / sp * self.VMAX
		shield = self.shield if self.shield and self.shield != seat else None
		frames, out = self.simulate(self.stones, stone_id, vx, vy, skill=skill, curve=curve, shield=shield)
		if shield:
			self.shield = None  # 상대 턴 한 번 막고 끝
		if skill:
			self.skill_left[seat].remove(skill)
			self.skill_used[seat] += 1
			if skill == "shield":
				self.shield = seat
			room.notice(f"{self.names[seat]} 님이 {SKILL_NAMES[skill]} 스킬을 썼어요!")
		self.shots += 1
		lost = {s: sum(1 for i in out if (i < 100) == (s == "black")) for s in self.SEATS}
		self.last = {"seat": seat, "stone": stone_id, "out": out, "skill": skill}
		duration = len(frames) / 30
		self.busy_until = time.time() + duration
		room.emit({"type": "shot", "seat": seat, "skill": skill, "frames": frames, "out": out})
		if lost[self.other(seat)]:
			room.notice(f"{self.names[seat]} 님이 {lost[self.other(seat)]}개를 쳐냈어요!")
		mine, theirs = self.alive(seat), self.alive(self.other(seat))
		if not theirs or not mine:
			self.status = "over"
			self.turn = None
			if not theirs and not mine:
				self.winner, self.reason = None, "둘 다 마지막 돌이 나갔어요. 무승부!"
			else:
				w = seat if mine else self.other(seat)
				self.winner = w
				self.wins[w] += 1
				self.reason = f"{self.names[w]} 님이 이겼어요! (남은 돌 {len(self.alive(w))}개)"
			room.notice(f"🏁 {self.reason}")
			return
		self.turn = self.other(seat)
		self._arm_bot()

	def _arm_bot(self):
		if self.status == "playing" and self.turn in self.bots:
			self.bot_due = max(time.time(), self.busy_until) + self.BOT_DELAY

	# ── 컴퓨터: 판 밖까지 밀어낼 수 있는 가장 쉬운 정면 샷 ──
	def bot_shot(self, seat):
		"""(stone_id, vx, vy, skill). 정면으로 맞히면 같은 무게의 돌은 속도를 거의 그대로 넘겨받는다고 보고,
		과녁 돌이 판 밖까지 갈 속도를 거꾸로 계산. 가는 길이 막힌 샷은 빼고, 필요한 속도가 가장 작은 걸 고름."""
		B, R, mu = self.BOARD, self.R, self.FRICTION
		mine, theirs = self.alive(seat), self.alive(self.other(seat))
		others = mine + theirs
		best = None
		for a in mine:
			for b in theirs:
				dx, dy = b["x"] - a["x"], b["y"] - a["y"]
				dist = math.hypot(dx, dy)
				if dist < 1:
					continue
				ux, uy = dx / dist, dy / dist
				# 가는 길에 다른 돌이 있으면 빼기
				blocked = False
				for c in others:
					if c is a or c is b:
						continue
					px, py = c["x"] - a["x"], c["y"] - a["y"]
					along = px * ux + py * uy
					if 0 < along < dist and abs(px * uy - py * ux) < 2 * R:
						blocked = True
						break
				if blocked:
					continue
				# 과녁이 이 방향으로 판 밖까지 가는 거리
				edge = min(((B - b["x"]) / ux if ux > 0 else (-b["x"] / ux if ux < 0 else 1e9)),
						   ((B - b["y"]) / uy if uy > 0 else (-b["y"] / uy if uy < 0 else 1e9)))
				travel = dist - 2 * R
				vc2 = 2 * mu * (edge + R) / (((1 + self.E) / 2) ** 2)
				v0 = math.sqrt(vc2 + 2 * mu * travel) * 1.12
				if best is None or v0 < best[0]:
					best = (v0, a["id"], ux, uy)
		if best is None:  # 다 막혔으면 가장 가까운 상대 돌 쪽으로 세게
			a = self.rng.choice(mine)
			b = min(theirs, key=lambda t: math.hypot(t["x"] - a["x"], t["y"] - a["y"]))
			d = math.hypot(b["x"] - a["x"], b["y"] - a["y"]) or 1
			best = (self.VMAX * 0.8, a["id"], (b["x"] - a["x"]) / d, (b["y"] - a["y"]) / d)
		v0, sid, ux, uy = best
		skill = None
		left = self.skill_left[seat] if self.skills_on and self.skill_used[seat] < self.SKILL_USES else []
		if v0 > self.VMAX and "ice" in left:
			skill, v0 = "ice", v0 * math.sqrt(0.4)
		elif v0 > self.VMAX and "heavy" in left:
			skill = "heavy"
		elif len(theirs) >= 3 and "bomb" in left and self.rng.random() < 0.35:
			skill = "bomb"
		ang = math.atan2(uy, ux) + self.rng.gauss(0, 0.035)  # 사람처럼 살짝 빗나감
		v = min(self.VMAX, v0)
		return sid, math.cos(ang) * v, math.sin(ang) * v, skill

	def tick(self, room, now):
		if self.status != "playing" or self.turn not in self.bots or now < self.bot_due:
			return False
		sid, vx, vy, skill = self.bot_shot(self.turn)
		self._shoot(room, self.turn, sid, vx, vy, skill)
		return True

	# ── 메시지 ──
	def on_message(self, room, peer, data):
		kind = data.get("type")
		seat = self.seat_of(peer.pid)
		if kind == "sit":
			if seat:
				return False, "이미 앉아 있어요."
			if self.status == "playing":
				return False, "판이 진행 중이에요. 끝나면 앉을 수 있어요."
			free = [s for s in self.SEATS if not self.seats[s]]
			want = data.get("seat")
			target = want if want in free else (free[0] if free and want in (None, "any") else None)
			if not target:
				return False, "빈 자리가 없어요."
			self.seats[target], self.names[target] = peer.pid, peer.name
			room.notice(f"{peer.name} 님이 {'흑' if target == 'black' else '백'}돌로 앉았어요.")
			return True, None
		if kind == "stand":
			if not seat or self.status == "playing":
				return False, "판이 진행 중이에요. 그만하려면 기권하세요." if seat else None
			self.seats[seat], self.names[seat] = None, ""
			room.notice(f"{peer.name} 님이 자리에서 일어났어요.")
			return True, None
		if kind == "add-bot":
			free = [s for s in self.SEATS if not self.seats[s]]
			if not seat or self.status == "playing" or not free:
				return False, "먼저 자리에 앉으세요." if not seat else None
			s = free[0]
			self.seats[s], self.names[s] = f"bot:{s}", self.BOT_NAME
			self.bots.add(s)
			room.notice("🤖 컴퓨터가 들어왔어요.")
			return True, None
		if kind == "remove-bot":
			s = data.get("seat")
			if not seat or s not in self.bots or self.status == "playing":
				return False, None
			self.bots.discard(s)
			self.seats[s], self.names[s] = None, ""
			room.notice("🤖 컴퓨터가 나갔어요.")
			return True, None
		if kind == "options":
			if not seat or self.status == "playing":
				return False, None
			if data.get("count") in (5, 8):
				self.count = data["count"]
			if isinstance(data.get("skills"), bool):
				self.skills_on = data["skills"]
			self.reset()
			return True, None
		if kind in ("start", "rematch"):
			if not seat or self.status == "playing":
				return False, None
			if not all(self.seats.values()):
				return False, "상대가 있어야 시작해요. 컴퓨터를 넣어도 돼요."
			self.reset()
			self.status = "playing"
			self.turn = self.starter
			self.starter = self.other(self.starter)  # 다음 판은 반대쪽부터
			self._arm_bot()
			room.notice(f"알까기 시작! {self.names[self.turn]} 님({'흑' if self.turn == 'black' else '백'})부터예요.")
			return True, None
		if kind == "flick":
			if self.status != "playing":
				return False, "아직 판이 시작되지 않았어요."
			if seat != self.turn:
				return False, "내 차례가 아니에요." if seat else "구경 중이에요."
			if time.time() < self.busy_until - 0.3:
				return False, "돌이 아직 움직이고 있어요."
			try:
				sid, vx, vy = int(data.get("stone")), float(data.get("vx")), float(data.get("vy"))
			except (TypeError, ValueError):
				return False, None
			if not (math.isfinite(vx) and math.isfinite(vy)) or math.hypot(vx, vy) < 30:
				return False, "조금 더 세게 당겨 주세요."
			if not any(st["id"] == sid and st["owner"] == seat for st in self.stones):
				return False, "내 돌만 튕길 수 있어요."
			skill = data.get("skill") or None
			if skill:
				if not self.skills_on or skill not in self.skill_left[seat] or self.skill_used[seat] >= self.SKILL_USES:
					return False, "그 스킬은 쓸 수 없어요."
			curve = 0
			if skill == "curve":
				curve = 1 if data.get("curve") == 1 else -1
			self._shoot(room, seat, sid, vx, vy, skill, curve)
			return True, None
		if kind == "resign":
			if self.status != "playing" or not seat:
				return False, None
			w = self.other(seat)
			self.status, self.turn, self.winner = "over", None, w
			self.wins[w] += 1
			self.reason = f"{self.names[seat]} 님이 기권했어요."
			room.notice(f"🏁 {self.reason}")
			return True, None
		return False, None

	def on_join(self, room, peer):
		seat = self.seat_of(peer.pid)
		if seat:
			self.names[seat] = peer.name

	def on_leave(self, room, pid):
		seat = self.seat_of(pid)
		if not seat:
			return None
		name = self.names[seat]
		if self.status == "playing":
			w = self.other(seat)
			self.status, self.turn, self.winner = "over", None, w
			self.wins[w] += 1
			self.reason = f"{name} 님이 나가서 판이 끝났어요."
		self.seats[seat], self.names[seat] = None, ""
		return f"{name} 님의 자리가 비었어요."

	def snapshot(self, room, pid=None):
		return {
			"board": self.BOARD, "radius": self.R, "vmax": self.VMAX,
			"stones": [{"id": st["id"], "owner": st["owner"], "x": round(st["x"], 1), "y": round(st["y"], 1)} for st in self.stones],
			"count": self.count, "skills_on": self.skills_on, "status": self.status, "turn": self.turn,
			"winner": self.winner, "reason": self.reason, "shots": self.shots, "shield": self.shield, "last": self.last,
			"busy": max(0.0, round(self.busy_until - time.time(), 2)),
			"skills": {s: {"left": self.skill_left[s], "used": self.skill_used[s], "max": self.SKILL_USES} for s in self.SEATS},
			"seats": {s: ({"name": self.names[s], "bot": s in self.bots, "online": s in self.bots or p in room.peers,
						   "left": len(self.alive(s)), "wins": self.wins[s]} if p else None) for s, p in self.seats.items()},
		}


SKILL_NAMES = {"heavy": "💪 무거운 돌", "ice": "🧊 빙판", "shield": "🛡 방패", "bomb": "💥 폭탄", "curve": "↪️ 커브샷"}


LOGICS = {"omok": OmokLogic, "othello": OthelloLogic, "catchmind": CatchLogic, "dots": DotsLogic, "alkkagi": AlkkagiLogic, "augomok": AugOmokLogic, "baseball": BaseballLogic, "magu": MaguLogic, "battleship": BattleshipLogic, "fishing": FishingLogic, "shell": ShellLogic, "hideseek": HideSeekLogic}


@dataclass
class GameRoom:
	room_id: str
	kind: str
	token: str
	title: str
	owner_id: int | None
	owner: str
	public: bool
	created_at: float
	logic: object
	peers: dict = field(default_factory=dict)  # pid → Peer
	chat: list = field(default_factory=list)
	last_active: float = 0.0
	away: dict = field(default_factory=dict)  # pid → 끊긴 시각 (자리 지킨 플레이어)
	_notices: list = field(default_factory=list)
	_events: list = field(default_factory=list)

	def notice(self, text):
		self._notices.append(text)

	def emit(self, data, to=None, exclude=None):
		"""상태와 따로 바로 보낼 메시지 (그림 선 등). to=pid 면 그 사람만, exclude=pid 면 그 사람 빼고."""
		self._events.append((data, to, exclude))

	def info(self, with_token=True):
		data = {
			"id": self.room_id,
			"kind": self.kind,
			"title": self.title,
			"owner_id": self.owner_id,
			"owner": self.owner,
			"public": self.public,
			"created_at": self.created_at,
			"peers": len(self.peers),
			"status": getattr(self.logic, "status", ""),
			"seats_open": sum(1 for p in getattr(self.logic, "seats", {}).values() if not p),
		}
		if with_token:
			data["token"] = self.token
		return data


class GameError(Exception):
	def __init__(self, message, status=400):
		super().__init__(message)
		self.status = status


class GameHub:
	def __init__(self, max_rooms=MAX_ROOMS, seat_grace=SEAT_GRACE):
		self.rooms: dict[str, GameRoom] = {}
		self.max_rooms = max_rooms
		self.seat_grace = seat_grace
		self._reaper = None

	async def start(self):
		self._reaper = asyncio.create_task(self._reap_loop())
		self._ticker = asyncio.create_task(self._tick_loop())

	async def stop(self):
		if self._reaper:
			self._reaper.cancel()
		if getattr(self, "_ticker", None):
			self._ticker.cancel()
		for room_id in list(self.rooms):
			await self.close_room(room_id, "서버가 다시 시작돼 방이 닫혔어요.")

	async def _reap_loop(self):
		while True:
			await asyncio.sleep(5)
			await self.reap()

	async def _tick_loop(self):
		while True:
			await asyncio.sleep(TICK)
			await self.tick()

	async def tick(self, now=None):
		"""제한 시간이 있는 게임(그림 맞추기 등) 의 시간 진행."""
		now = now or time.time()
		for room in list(self.rooms.values()):
			tick = getattr(room.logic, "tick", None)
			if tick and tick(room, now):
				await self._flush(room, push=True)

	async def reap(self, now=None):
		now = now or time.time()
		for room in list(self.rooms.values()):
			# 끊긴 플레이어 자리 정리
			for pid, since in list(room.away.items()):
				if pid in room.peers:
					room.away.pop(pid, None)
				elif now - since >= self.seat_grace:
					room.away.pop(pid, None)
					msg = room.logic.on_leave(room, pid)
					if msg:
						room.notice(msg)
						await self._flush(room, push=True)
			if now - room.created_at >= ROOM_TTL:
				await self.close_room(room.room_id, "방 시간이 끝났어요.")
			elif not room.peers and now - room.last_active >= IDLE_CLOSE:
				await self.close_room(room.room_id, "아무도 없어 방을 닫았어요.")

	def create_room(self, payload):
		kind = payload.get("kind")
		if kind not in LOGICS:
			raise GameError("모르는 게임이에요.")
		if len(self.rooms) >= self.max_rooms:
			raise GameError("지금은 방이 너무 많아요. 잠시 뒤 다시 시도해 주세요.", status=409)
		room_id = secrets.token_hex(4)
		while room_id in self.rooms:
			room_id = secrets.token_hex(4)
		now = time.time()
		room = GameRoom(
			room_id=room_id, kind=kind, token=secrets.token_urlsafe(12),
			title=" ".join(str(payload.get("title") or "").split())[:40] or "한 판 해요",
			owner_id=payload.get("owner_id"), owner=str(payload.get("owner") or "")[:40],
			public=bool(payload.get("public")), created_at=now, logic=LOGICS[kind](), last_active=now,
		)
		self.rooms[room_id] = room
		log.info("게임 방 생성 %s %s (%s)", kind, room_id, room.owner)
		return room

	async def close_room(self, room_id, reason="방이 닫혔어요."):
		room = self.rooms.pop(room_id, None)
		if room is None:
			return False
		for peer in list(room.peers.values()):
			await self._send(peer, {"type": "end", "reason": reason})
			try:
				await peer.ws.close()
			except (ConnectionResetError, RuntimeError):
				pass
		return True

	async def _send(self, peer, data):
		if peer is None or peer.ws.closed:
			return
		try:
			await peer.ws.send_json(data)
		except (ConnectionResetError, RuntimeError):
			pass

	async def _broadcast(self, room, data):
		await asyncio.gather(*(self._send(p, data) for p in list(room.peers.values())))

	async def _push_state(self, room):
		await self._flush(room, push=True)

	async def _flush(self, room, push=False):
		"""쌓인 알림(채팅 줄)·이벤트를 보내고, push 면 각자에게 상태도 보냄."""
		notices, room._notices = room._notices, []
		for text in notices:
			item = {"type": "chat", "system": True, "text": text, "at": int(time.time())}
			room.chat = (room.chat + [item])[-CHAT_HISTORY:]
			await self._broadcast(room, item)
		events, room._events = room._events, []
		for data, to, exclude in events:
			targets = [room.peers.get(to)] if to else [p for pid, p in room.peers.items() if pid != exclude]
			await asyncio.gather(*(self._send(p, data) for p in targets if p))
		if not push:
			return
		peers = self._peer_list(room)
		# 사람마다 볼 수 있는 게 다를 수 있음 (그림 맞추기의 제시어 등) → 각자 따로
		await asyncio.gather(*(self._send(p, {"type": "state", "state": room.logic.snapshot(room, p.pid), "peers": peers, "you": room.logic.seat_of(p.pid)})
							   for p in list(room.peers.values())))

	def _peer_list(self, room):
		return [{"name": p.name, "seat": room.logic.seat_of(p.pid)} for p in room.peers.values()]

	async def handle(self, request):
		room = self.rooms.get(request.match_info["room_id"])
		token = request.query.get("token", "")
		if room is None or not token or not hmac.compare_digest(token, room.token):
			return web.Response(status=404, text="no such room")
		pid = str(request.query.get("pid", ""))[:64]
		if len(pid) < 16:
			return web.Response(status=400, text="bad pid")
		if pid not in room.peers and len(room.peers) >= MAX_PEERS:
			return web.Response(status=429, text="room full")

		ws = web.WebSocketResponse(heartbeat=20, max_msg_size=MAX_MSG)
		await ws.prepare(request)
		peer = Peer(pid=pid, ws=ws, name=_clean_name(request.query.get("name"), f"손님{secrets.randbelow(900) + 100}"))
		old = room.peers.get(pid)
		room.peers[pid] = peer
		room.away.pop(pid, None)
		room.last_active = time.time()
		if old is not None:  # 같은 사람이 새 창으로 들어오면 예전 연결은 닫음
			await self._send(old, {"type": "end", "reason": "다른 창에서 이 방을 열었어요."})
			await old.ws.close()
		room.logic.on_join(room, peer)
		await ws.send_json({"type": "hello", "room": room.info(with_token=False), "seat": room.logic.seat_of(pid), "chat": room.chat})
		if old is None:
			room.notice(f"{peer.name} 님이 들어왔어요.")
		await self._flush(room, push=True)

		try:
			async for msg in ws:
				if msg.type == WSMsgType.ERROR:
					break
				if msg.type != WSMsgType.TEXT:
					continue
				try:
					data = json.loads(msg.data)
				except ValueError:
					continue
				if not isinstance(data, dict):
					continue
				room.last_active = time.time()
				await self._on_message(room, peer, data)
		finally:
			if room.peers.get(pid) is peer:
				room.peers.pop(pid, None)
				if room.logic.seat_of(pid):
					room.away[pid] = time.time()  # 잠깐 기다려 줌
				room.notice(f"{peer.name} 님이 나갔어요.")
				if room.room_id in self.rooms:
					await self._push_state(room)
		return ws

	async def _on_message(self, room, peer, data):
		if data.get("type") == "chat":
			now = time.time()
			text = " ".join(str(data.get("text") or "").split())[:CHAT_MAX_CHARS]
			if not text or now - peer.last_chat < CHAT_MIN_INTERVAL:
				return
			peer.last_chat = now
			on_chat = getattr(room.logic, "on_chat", None)
			if on_chat:  # 그림 맞추기: 정답이면 채팅 대신 '정답!' 으로
				handled, changed = on_chat(room, peer, text)
				await self._flush(room, push=changed)
				if handled:
					return
			item = {"type": "chat", "name": peer.name, "seat": room.logic.seat_of(peer.pid), "text": text, "at": int(now)}
			room.chat = (room.chat + [item])[-CHAT_HISTORY:]
			await self._broadcast(room, item)
			return
		changed, error = room.logic.on_message(room, peer, data)
		if error:
			await self._send(peer, {"type": "error", "text": error})
		await self._flush(room, push=changed)


def add_game_routes(app, hub: GameHub):
	async def create(request):
		try:
			payload = await request.json()
		except json.JSONDecodeError:
			payload = {}
		try:
			room = hub.create_room(payload)
		except GameError as exc:
			return web.json_response({"error": str(exc)}, status=exc.status)
		return web.json_response(room.info(), status=201)

	async def listing(request):
		return web.json_response({"rooms": [r.info() for r in hub.rooms.values()]})

	async def detail(request):
		room = hub.rooms.get(request.match_info["room_id"])
		if room is None:
			return web.json_response({"error": "방이 없습니다."}, status=404)
		return web.json_response(room.info())

	async def delete(request):
		ok = await hub.close_room(request.match_info["room_id"], "방장이 방을 닫았어요.")
		return web.json_response({"closed": ok}, status=200 if ok else 404)

	app.router.add_post("/games", create)
	app.router.add_get("/games", listing)
	app.router.add_get("/games/{room_id}", detail)
	app.router.add_delete("/games/{room_id}", delete)
	app.router.add_get("/relay/ws/game/{room_id}", hub.handle)
