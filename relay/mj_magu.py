"""🥎 1:1 숫자 마구 + 스킬 — 같은 숫자를 여러 번 써도 되는 숫자 야구 (3~8자리).

규칙
- 둘 다 비밀 숫자(3~8자리, 같은 숫자 여러 번 가능, 0 가능)를 정하고 번갈아 맞힘
- S·B 는 **정답 쪽에서** 셈: 정답의 자리마다, 그 자리를 맞혔으면 S, 못 맞혔지만 그 숫자가 추측 어딘가에 있으면 B
  (정답 111 · 추측 123 → 1S 2B / 정답 123 · 추측 111 → 1S 0B). 하나도 없으면 OUT
- 선공이 먼저 다 맞히면 후공에게 마지막 기회 1번 (같은 횟수) → 둘 다 맞히면 무승부
- 한 턴 60초(7·8자리는 90초) — 넘기면 그 턴은 그냥 지나감
- 스킬(켜면): 종류별로 3·4자리 1번, 5·6자리 2번, 7·8자리 3번. 한 턴에 하나, 쓰고도 추측은 그대로 함

mj_baseball.py 와 뼈대가 같지만 판정·스킬·컴퓨터가 달라 따로 둠 (숫자 야구는 건드리지 않음).
"""

import itertools
import random
import time

MIN_DIGITS, MAX_DIGITS = 3, 8
DIGITS = "0123456789"
EXACT_DIGITS = 4         # 여기까지는 컴퓨터가 후보를 전부 따짐 (10^4), 그 위는 시간 한도 안에서 찾기
BOT_THINK = 0.1          # 긴 자리에서 컴퓨터가 후보를 찾는 시간 한도(초) — 릴레이가 다른 방을 못 돌보는 시간이라 짧게
BOT_DELAY = 3.0          # 사람이 결과 연출을 읽을 시간
BOT_SKILL_DELAY = 3.8   # 컴퓨터가 스킬을 쓴 뒤엔 읽을 시간을 주고 추측
BOT_NAME = "🤖 컴퓨터"
# 컴퓨터 난이도: 쉬움 = 최근 결과 (자리 수 ÷ 2 + 1)개만 기억·스킬 없음 / 보통 = 다 기억·방패만 / 어려움 = 다 기억·스킬 모두
BOT_LEVELS = ("easy", "normal", "hard")
BOT_SKILLS = {"easy": set(), "normal": {"shield"}, "hard": None}
BOT_FORGETFUL = {"easy"}

# id: (아이콘, 이름, 설명, 상대에게 거는 방해인지 — 방패로 막힘)
SKILLS = {
	"scout": ("🔍", "정찰", "상대 숫자에 들어 있는 숫자 하나와 그 개수를 알려 줘요 (자리는 비밀)", True),
	"count": ("🔢", "개수 세기", "숫자 하나를 골라 상대 숫자에 몇 개 들었는지 알아내요", True),
	"exclude": ("❌", "지우개", "상대 숫자에 없는 숫자 3개를 알려 줘요", True),
	"pos": ("🎯", "위치 탐지", "이번 턴 추측은 자리마다 보여 줘요 — 맞으면 S, 그 숫자가 다른 자리에 있으면 B", False),
	"double": ("✌️", "더블 찬스", "이번 턴에 두 번 추측해요", False),
	"swap": ("🔀", "바꿔치기", "내 숫자 한 자리를 다른 숫자로 바꿔요 — 상대가 모은 결과가 헷갈려져요", False),
	"fog": ("🌫", "안개", "상대의 다음 추측 결과를 상대에게 가려요", True),
	"shield": ("🛡", "방패", "상대가 다음에 거는 방해 스킬(정찰·개수 세기·지우개·안개) 하나를 막아요", False),
}


def judge(secret, guess):
	"""정답 쪽에서 셈: 자리를 맞히면 S, 못 맞힌 정답 자리의 숫자가 추측 어딘가에 있으면 B."""
	s = b = 0
	for a, g in zip(secret, guess):
		if a == g:
			s += 1
		elif a in guess:
			b += 1
	return s, b


def marks(secret, guess):
	"""자리마다 'S' / 'B' / '-'."""
	return ["S" if g == secret[i] else "B" if g in secret else "-" for i, g in enumerate(guess)]


def valid_number(value, n):
	return isinstance(value, str) and len(value) == n and value.isascii() and value.isdigit()


def skill_uses(n):
	return 1 if n <= 4 else 2 if n <= 6 else 3


def turn_limit(n):
	return 60 if n <= 6 else 90


def max_turns(n):
	"""둘 다 이만큼 던지면 무승부 (바꿔치기로 끝없이 가는 걸 막음)."""
	return 25 if n <= 4 else 30 if n <= 6 else 40


class MaguLogic:
	kind = "magu"
	SEATS = ("p1", "p2")

	def __init__(self, rng=None):
		self.rng = rng or random.Random()
		self.seats = {s: None for s in self.SEATS}
		self.names = {s: "" for s in self.SEATS}
		self.bots = set()
		self.wins = {s: 0 for s in self.SEATS}
		self.draws = 0
		self.digits = 3
		self.skills_on = True
		self.bot_level = "normal"
		self.starter = "p1"
		self.reset()

	def reset(self):
		self.status = "waiting"          # waiting / setup / playing / over
		self.secret = {s: None for s in self.SEATS}
		self.history = {s: [] for s in self.SEATS}   # s 가 던진 추측 (상대 숫자 기준) + 바꿔치기 표시
		self.turn = None
		self.first = None
		self.turn_started = 0.0
		self.turns = {s: 0 for s in self.SEATS}
		self.hit = {s: False for s in self.SEATS}
		self.used = {s: [] for s in self.SEATS}
		self.skill_this_turn = False
		self.pos_now = {s: False for s in self.SEATS}
		self.guesses_left = 1
		self.fog = {s: False for s in self.SEATS}    # s 의 다음 결과가 s 에게 가려짐
		self.shield = {s: False for s in self.SEATS}
		self.known = {s: {"in": [], "out": [], "count": {}} for s in self.SEATS}
		self.bot_last = {s: None for s in self.SEATS}   # 컴퓨터가 지난번에 찾은 후보 (다음 찾기의 출발점)
		self.swaps = {s: 0 for s in self.SEATS}
		self.winner = None
		self.reason = ""
		self.bot_due = 0.0

	# ── 공통 ──
	def seat_of(self, pid):
		return next((s for s, p in self.seats.items() if p == pid and s not in self.bots), None)

	def other(self, s):
		return "p2" if s == "p1" else "p1"

	def _finish(self, room, winner, reason):
		self.status = "over"
		self.turn = None
		self.winner = winner
		self.reason = reason
		if winner:
			self.wins[winner] += 1
		else:
			self.draws += 1
		room.notice(f"🏁 {reason}")
		room.emit({"type": "over", "winner": winner, "reason": reason, "secret": self.secret})

	def _begin_play(self, room):
		self.status = "playing"
		self.first = self.starter
		self.starter = self.other(self.starter)
		self._start_turn(self.first)
		room.notice(f"🥎 플레이볼! {self.names[self.first]} 님 선공. 상대 숫자 {self.digits}자리를 맞혀요.")

	def _start_turn(self, s):
		self.turn = s
		self.turn_started = time.time()
		self.skill_this_turn = False
		self.guesses_left = 1
		self.pos_now = {x: False for x in self.SEATS}
		if s in self.bots:
			self.bot_due = time.time() + BOT_DELAY

	def _end_turn(self, room):
		s, o = self.turn, self.other(self.turn)
		self.turns[s] += 1
		if self.hit[s]:
			if self.turns[o] < self.turns[s]:
				room.notice(f"🔥 {self.names[s]} 님이 다 맞혔어요! {self.names[o]} 님에게 마지막 기회!")
				room.emit({"type": "last-chance", "seat": o})
				self._start_turn(o)
				return
			if self.hit[o]:
				self._finish(room, None, "둘 다 맞혔어요. 무승부!")
			else:
				self._finish(room, s, f"{self.names[s]} 님이 {self.turns[s]}번 만에 맞혔어요! 🎉")
			return
		if self.hit[o]:  # 마지막 기회를 놓침
			self._finish(room, o, f"{self.names[o]} 님 승리! ({self.names[s]} 님이 마지막 기회를 놓쳤어요)")
			return
		limit = max_turns(self.digits)
		if self.turns[s] >= limit and self.turns[o] >= limit:
			self._finish(room, None, f"{limit}번씩 던져도 아무도 못 맞혔어요. 무승부!")
			return
		self._start_turn(o)

	# ── 행동 (사람·컴퓨터 같이 씀) ──
	def _act_guess(self, room, s, value):
		if not valid_number(value, self.digits):
			return False, f"숫자 {self.digits}개를 넣어 주세요."
		o = self.other(s)
		sc, bc = judge(self.secret[o], value)
		entry = {"guess": value, "s": sc, "b": bc, "hidden": self.fog[s], "pos": marks(self.secret[o], value) if self.pos_now[s] else None}
		self.fog[s] = False
		self.history[s].append(entry)
		ev = {"type": "result", "seat": s, "guess": value, "s": sc, "b": bc, "n": self.digits, "pos": entry["pos"]}
		hide = entry["hidden"] and sc < self.digits
		if hide:  # 안개: 던진 사람에게만 결과를 가림 (다 맞힌 건 가리지 않음)
			entry["hidden"] = True
			room.emit(ev, exclude=self.seats[s])
			room.emit({**ev, "s": None, "b": None, "pos": None, "hidden": True}, to=self.seats[s])
		else:
			entry["hidden"] = False
			room.emit(ev)
		text = "가려짐 🌫" if hide else ("홈런! 다 맞혔어요" if sc == self.digits else "OUT" if sc + bc == 0 else f"{sc}S {bc}B")
		if not hide:
			room.notice(f"🥎 {self.names[s]}: {value} → {text}")
		else:
			room.notice(f"🥎 {self.names[s]}: {value} → 🌫 안개 속 결과")
		if sc == self.digits:
			self.hit[s] = True
			self._end_turn(room)
			return True, None
		self.guesses_left -= 1
		if self.guesses_left > 0:
			return True, None
		self._end_turn(room)
		return True, None

	def _act_skill(self, room, s, sid, data=None):
		if not self.skills_on:
			return False, "이 판은 스킬 없이 해요."
		if sid not in SKILLS:
			return False, None
		uses = skill_uses(self.digits)
		if self.used[s].count(sid) >= uses:
			return False, f"이 스킬은 다 썼어요. (종류별로 한 판에 {uses}번)"
		if self.skill_this_turn:
			return False, "스킬은 한 턴에 하나만 써요."
		o = self.other(s)
		icon, name, _, hostile = SKILLS[sid]
		private = None
		target = str((data or {}).get("digit", ""))
		if sid == "count" and not (len(target) == 1 and target in DIGITS):
			return False, "개수를 셀 숫자 하나를 골라 주세요."
		if sid == "swap":
			try:
				i, d = int((data or {}).get("pos")), str((data or {}).get("digit"))
			except (TypeError, ValueError):
				return False, "바꿀 자리와 새 숫자를 골라 주세요."
			sec = self.secret[s]
			if not (0 <= i < self.digits) or not (len(d) == 1 and d in DIGITS) or d == sec[i]:
				return False, "자리를 고르고, 그 자리의 지금 숫자와 다른 숫자로 바꿔요."
			self.secret[s] = sec[:i] + d + sec[i + 1:]
			self.swaps[s] += 1
			self.history[o].append({"swap": True})
		self.used[s].append(sid)
		self.skill_this_turn = True
		if hostile and self.shield[o]:
			self.shield[o] = False
			room.notice(f"🛡 {self.names[o]} 님의 방패가 {self.names[s]} 님의 {icon} {name} 을(를) 막았어요!")
			room.emit({"type": "skill", "seat": s, "id": sid, "icon": icon, "name": name, "blocked": True})
			return True, None
		if sid == "scout":
			pool = sorted(set(self.secret[o]) - set(self.known[s]["count"]))
			if pool:
				d = self.rng.choice(pool)
				n = self.secret[o].count(d)
				self._learn(s, d, n)
				private = f"🔍 상대 숫자에 {d} 가 {n}개 들어 있어요!"
			else:
				private = "🔍 들어 있는 숫자는 이미 다 알고 있어요."
		elif sid == "count":
			n = self.secret[o].count(target)
			self._learn(s, target, n)
			private = f"🔢 상대 숫자에 {target} 는 {n}개 있어요." if n else f"🔢 상대 숫자에 {target} 는 없어요."
		elif sid == "exclude":
			pool = [d for d in DIGITS if d not in self.secret[o] and d not in self.known[s]["out"]]
			got = sorted(self.rng.sample(pool, min(3, len(pool))))
			for d in got:
				self._learn(s, d, 0)
			private = f"❌ 상대 숫자에 없는 숫자: {', '.join(got)}" if got else "❌ 없는 숫자는 이미 다 알고 있어요."
		elif sid == "pos":
			self.pos_now[s] = True
		elif sid == "double":
			self.guesses_left += 1
		elif sid == "fog":
			self.fog[o] = True
		elif sid == "shield":
			self.shield[s] = True
		room.notice(f"{icon} {self.names[s]} 님이 '{name}' 스킬을 썼어요!")
		room.emit({"type": "skill", "seat": s, "id": sid, "icon": icon, "name": name, "private": None})
		if private:
			room.emit({"type": "intel", "text": private}, to=self.seats[s])
		return True, None

	def _learn(self, s, d, n):
		"""s 가 스킬로 알아낸 것: 상대 숫자에 d 가 n 개."""
		k = self.known[s]
		k["count"][d] = n
		side, off = ("in", "out") if n else ("out", "in")
		if d not in k[side]:
			k[side].append(d)
		if d in k[off]:
			k[off].remove(d)

	# ── 메시지 ──
	def on_message(self, room, peer, data):
		kind = data.get("type")
		seat = self.seat_of(peer.pid)
		busy = self.status in ("setup", "playing")
		if kind == "sit":
			if seat:
				return False, "이미 앉아 있어요."
			if busy:
				return False, "판이 진행 중이에요. 끝나면 앉을 수 있어요."
			free = [s for s in self.SEATS if not self.seats[s]]
			want = data.get("seat")
			target = want if want in free else (free[0] if free and want in (None, "any") else None)
			if not target:
				return False, "빈 자리가 없어요."
			self.seats[target], self.names[target] = peer.pid, peer.name
			room.notice(f"{peer.name} 님이 앉았어요.")
			return True, None
		if kind == "stand":
			if not seat or busy:
				return False, "판이 진행 중이에요. 그만하려면 기권하세요." if seat else None
			self.seats[seat], self.names[seat] = None, ""
			room.notice(f"{peer.name} 님이 자리에서 일어났어요.")
			return True, None
		if kind == "add-bot":
			free = [s for s in self.SEATS if not self.seats[s]]
			if not seat or busy or not free:
				return False, "먼저 자리에 앉으세요." if not seat else None
			s = free[0]
			self.seats[s], self.names[s] = f"bot:{s}", BOT_NAME
			self.bots.add(s)
			room.notice("🤖 컴퓨터가 들어왔어요.")
			return True, None
		if kind == "remove-bot":
			s = data.get("seat")
			if not seat or s not in self.bots or busy:
				return False, None
			self.bots.discard(s)
			self.seats[s], self.names[s] = None, ""
			return True, None
		if kind == "options":
			if not seat or busy:
				return False, None
			if type(data.get("digits")) is int and MIN_DIGITS <= data["digits"] <= MAX_DIGITS:
				self.digits = data["digits"]
			if isinstance(data.get("skills"), bool):
				self.skills_on = data["skills"]
			if data.get("bot_level") in BOT_LEVELS:
				self.bot_level = data["bot_level"]
			self.reset()
			return True, None
		if kind in ("start", "rematch"):
			if not seat or busy:
				return False, None
			if not all(self.seats.values()):
				return False, "상대가 있어야 시작해요. 컴퓨터를 넣어도 돼요."
			self.reset()
			self.status = "setup"
			for s in self.bots:
				self.secret[s] = "".join(self.rng.choice(DIGITS) for _ in range(self.digits))
			room.notice(f"🥎 각자 비밀 숫자 {self.digits}자리를 정하세요. (같은 숫자를 여러 번 써도 돼요, 0 도 돼요)")
			return True, None
		if kind == "secret":
			if self.status != "setup" or not seat:
				return False, None
			value = str(data.get("value") or "")
			if not valid_number(value, self.digits):
				return False, f"숫자 {self.digits}개로 정해 주세요."
			first_time = self.secret[seat] is None
			self.secret[seat] = value
			if first_time:
				room.notice(f"🔒 {peer.name} 님이 숫자를 정했어요.")
			if all(self.secret.values()):
				self._begin_play(room)
			return True, None
		if kind == "resign":
			if not busy or not seat:
				return False, None
			self._finish(room, self.other(seat), f"{self.names[seat]} 님이 기권했어요.")
			return True, None
		if kind in ("guess", "skill"):
			if self.status != "playing":
				return False, "아직 판이 시작되지 않았어요."
			if seat != self.turn:
				return False, "내 차례가 아니에요." if seat else "구경 중이에요."
			if kind == "guess":
				return self._act_guess(room, seat, str(data.get("value") or ""))
			return self._act_skill(room, seat, data.get("id"), data)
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
		if self.status in ("setup", "playing"):
			self._finish(room, self.other(seat), f"{name} 님이 나가서 판이 끝났어요.")
		self.seats[seat], self.names[seat] = None, ""
		return f"{name} 님의 자리가 비었어요."

	# ── 시간·컴퓨터 ──
	def tick(self, room, now):
		if self.status != "playing":
			return False
		if self.turn in self.bots:
			if now < self.bot_due:
				return False
			self.bot_act(room)
			return True
		if now - self.turn_started >= turn_limit(self.digits):
			s = self.turn
			room.notice(f"⏰ {self.names[s]} 님 시간 초과! 이번 턴은 지나가요.")
			self._end_turn(room)
			return True
		return False

	def _entries(self, s, memory=None):
		"""s 가 믿을 수 있는 결과 (상대가 마지막으로 바꿔치기한 뒤, 안개에 가려지지 않은 것)."""
		entries = []
		for e in self.history[s]:
			if e.get("swap"):
				entries = []  # 바꾼 뒤부터 다시
			elif not e["hidden"]:
				entries.append(e)
		return entries[-memory:] if memory else entries

	def _cost(self, c, entries, known):
		"""후보 c 가 아는 것과 얼마나 어긋나는지 (0 = 다 들어맞음)."""
		t = 0
		for e in entries:
			sc, bc = judge(c, e["guess"])
			t += abs(sc - e["s"]) + abs(bc - e["b"])
			if e["pos"] is not None:
				t += sum(x != y for x, y in zip(marks(c, e["guess"]), e["pos"]))
		if known:
			for d, n in known["count"].items():
				t += 2 * abs(c.count(d) - n)
		return t

	def candidates(self, s, use_known=True, memory=None):
		"""남은 후보 전부 — 짧은 자리(EXACT_DIGITS 이하)에서만 씀."""
		entries, known = self._entries(s, memory), self.known[s] if use_known else None
		return [c for c in map("".join, itertools.product(DIGITS, repeat=self.digits)) if self._cost(c, entries, known) == 0]

	def search(self, s, use_known=True, memory=None, budget=BOT_THINK):
		"""긴 자리: 시간 한도 안에서 아는 것과 가장 잘 맞는 후보 하나 → (후보, 어긋남).
		한 자리씩 바꿔 어긋남을 줄여 가고, 막히면 다른 데서 다시 시작. 지난번 후보에서 출발해 보통 금방 찾음."""
		entries, known = self._entries(s, memory), self.known[s] if use_known else None
		n, rng = self.digits, self.rng
		outs = set(k for k, v in known["count"].items() if v == 0) if known else set()
		alphabet = [d for d in DIGITS if d not in outs] or list(DIGITS)
		deadline = time.time() + budget
		best, best_cost = None, None
		start = self.bot_last[s]
		while True:
			cur = list(start) if start and len(start) == n else [rng.choice(alphabet) for _ in range(n)]
			start = None
			cost, stuck = self._cost("".join(cur), entries, known), 0
			while cost and stuck < 2 * n and time.time() < deadline:
				moves = []
				for i in rng.sample(range(n), n):
					keep = cur[i]
					for d in alphabet:
						if d == keep:
							continue
						cur[i] = d
						c = self._cost("".join(cur), entries, known)
						if not moves or c < moves[0][0]:
							moves = [(c, i, d)]
						elif c == moves[0][0]:
							moves.append((c, i, d))
					cur[i] = keep
				c, i, d = rng.choice(moves)
				stuck = 0 if c < cost else stuck + 1
				if c > cost:
					break
				cur[i], cost = d, c
			if best is None or cost < best_cost:
				best, best_cost = "".join(cur), cost
			if not best_cost or time.time() >= deadline:
				self.bot_last[s] = best
				return best, best_cost

	def _bot_pick(self, s):
		"""컴퓨터의 다음 추측과, 남은 후보 수(긴 자리에서는 알 수 없어 None)."""
		memory = self.digits // 2 + 1 if self.bot_level in BOT_FORGETFUL else None
		if self.digits <= EXACT_DIGITS:
			cands = self.candidates(s, memory=memory)
			if not cands:  # 바꿔치기로 정찰·개수 정보가 틀어졌을 수 있음 → 결과만으로, 그래도 없으면 아무거나
				cands = self.candidates(s, use_known=False) or ["".join(self.rng.choice(DIGITS) for _ in range(self.digits))]
			return self.rng.choice(cands), len(cands)
		guess, cost = self.search(s, memory=memory)
		if cost:  # 다 들어맞는 걸 못 찾음 → 스킬로 안 것은 빼고 한 번 더
			alt, alt_cost = self.search(s, use_known=False, memory=memory)
			if alt_cost < cost:
				guess = alt
		return guess, None

	def bot_act(self, room):
		s, o = self.turn, self.other(self.turn)
		guess, left = self._bot_pick(s)
		if self.skills_on and not self.skill_this_turn:
			pick, extra = self._bot_skill(s, o, left)
			if pick and self._act_skill(room, s, pick, extra)[0]:
				self.bot_due = time.time() + BOT_SKILL_DELAY
				return
		self._act_guess(room, s, guess)
		if self.status == "playing" and self.turn == s:  # 더블 찬스: 한 번 더
			self.bot_due = time.time() + BOT_DELAY

	def _bot_skill(self, s, o, left):
		allowed, uses = BOT_SKILLS[self.bot_level], skill_uses(self.digits)
		free = [k for k in SKILLS if self.used[s].count(k) < uses and (allowed is None or k in allowed)]
		n, t = self.digits, self.turns[s]
		opp_close = any(not e.get("swap") and not e["hidden"] and e["s"] >= n - 1 for e in self.history[o][-2:])
		if "swap" in free and opp_close:  # 상대가 거의 다 맞혔으면 한 자리 바꿔치기
			i = self.rng.randrange(n)
			return "swap", {"pos": i, "digit": self.rng.choice([x for x in DIGITS if x != self.secret[s][i]])}
		if "fog" in free and opp_close:
			return "fog", None
		mine = [e for e in self._entries(s)]
		near = bool(mine) and mine[-1]["s"] >= n - 1
		if "double" in free and ((left is not None and 2 <= left <= 6) or (left is None and near)):
			return "double", None
		# 나머지는 차례를 돌아가며 하나씩 (자리 수가 길면 여러 번 쓸 수 있음)
		plan = ("exclude", "scout", "count", "shield", "pos")[t % 5]
		if plan not in free:
			return None, None
		if plan == "count":
			unknown = [d for d in DIGITS if d not in self.known[s]["count"]]
			return ("count", {"digit": self.rng.choice(unknown)}) if unknown else (None, None)
		if plan == "pos" and t < 2:
			return None, None
		return plan, None

	# ── 보여 주기 ──
	def snapshot(self, room, pid=None):
		me = next((s for s, p in self.seats.items() if p == pid), None)
		over = self.status == "over"

		def view(s):
			out = []
			for e in self.history[s]:
				if e.get("swap"):
					out.append({"swap": True})
				elif e["hidden"] and me == s and not over:
					out.append({"guess": e["guess"], "s": None, "b": None, "pos": None, "hidden": True})
				else:
					out.append({**e, "pos": e["pos"] if (me in (s, self.other(s)) or over) else None})
			return out

		return {
			"status": self.status, "digits": self.digits, "skills_on": self.skills_on,
			"turn": self.turn, "first": self.first, "bot_level": self.bot_level, "winner": self.winner, "reason": self.reason,
			"elapsed": round(time.time() - self.turn_started, 2) if self.turn else None, "turn_limit": turn_limit(self.digits),
			"skill_uses": skill_uses(self.digits), "max_turns": max_turns(self.digits), "min_digits": MIN_DIGITS, "max_digits": MAX_DIGITS,
			"guesses_left": self.guesses_left if self.turn == me else None,
			"skill_this_turn": self.skill_this_turn,
			"last_chance": bool(self.turn and self.hit[self.other(self.turn)]),
			"my_secret": self.secret[me] if me else None,
			"secrets": self.secret if over else None,
			"ready": {s: self.secret[s] is not None for s in self.SEATS},
			"history": {s: view(s) for s in self.SEATS},
			"turns": self.turns,
			"used": self.used,
			"known": self.known[me] if me else None,
			"pos_now": bool(me and self.pos_now[me]), "my_shield": bool(me and self.shield[me]),
			"fogged": bool(me and self.fog[me]),
			"skills": [{"id": k, "icon": v[0], "name": v[1], "desc": v[2]} for k, v in SKILLS.items()],
			"draws": self.draws,
			"seats": {s: ({"name": self.names[s], "bot": s in self.bots, "online": s in self.bots or p in room.peers, "wins": self.wins[s]} if p else None)
					  for s, p in self.seats.items()},
		}
