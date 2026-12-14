"""실시간 대전 게임 (오목·오셀로·점 잇기·알까기·증목·숫자 야구·숫자 마구·함대 격침·낚시·야바위·숨바꼭질·그림 맞추기) — 방은 mj-relay 데몬(relay/mj_game.py)이 들고 있음.

방 만들기는 로그인 회원, 링크를 받은 사람은 로그인 없이 닉네임만으로 참여.
게임 종류는 KINDS 에 한 줄 + 방 화면 템플릿 하나.
"""

import hmac

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from main import og_cards, seo
from tools import relay_client

MAX_ROOMS_PER_USER = 3
KINDS = {
	"omok": {
		"title": "오목", "icon": "⚫", "eyebrow": "VERSUS · OMOK", "template": "games/omok_room.html",
		"intro": "방을 만들고 링크를 보내면 실시간으로 같이 둬요. 받은 사람은 로그인 없이 닉네임만 넣으면 돼요. 15×15, 흑 먼저, 다섯 개 이상 이으면 승리(자유룰).",
		"invite": "님이 오목 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 둘 수 있어요.",
		"placeholder": "방 이름 (예: 점심 내기 한 판)",
	},
	"othello": {
		"title": "오셀로", "icon": "⚪", "eyebrow": "VERSUS · OTHELLO", "template": "games/othello_room.html",
		"intro": "방을 만들고 링크를 보내면 실시간으로 같이 둬요. 받은 사람은 로그인 없이 닉네임만 넣으면 돼요. 8×8, 흑 먼저, 상대 돌을 끼우면 뒤집혀요. 끝났을 때 돌이 많은 쪽이 승리.",
		"invite": "님이 오셀로 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 둘 수 있어요.",
		"placeholder": "방 이름 (예: 커피 내기 오셀로)",
	},
	"dots": {
		"title": "점 잇기 땅따먹기", "icon": "🟦", "eyebrow": "VERSUS · DOTS & BOXES", "template": "games/dots_room.html",
		"intro": "방을 만들고 링크를 보내면 같이 해요. 받은 사람은 로그인 없이 닉네임만 넣으면 돼요. 차례에 선 하나를 긋고, 네모의 마지막 변을 닫으면 그 칸을 먹고 한 번 더! 2~4명, 혼자면 컴퓨터를 넣어서.",
		"invite": "님이 점 잇기 땅따먹기 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 쉬는 시간 땅따먹기)",
	},
	"alkkagi": {
		"title": "알까기", "icon": "🥌", "eyebrow": "VERSUS · ALKKAGI", "template": "games/alkkagi_room.html",
		"intro": "방을 만들고 링크를 보내면 같이 해요. 받은 사람은 로그인 없이 닉네임만 넣으면 돼요. 내 돌을 뒤로 당겼다 놓아서 상대 돌을 판 밖으로 쳐내요. 무거운 돌·빙판·방패·폭탄·커브샷 스킬, 혼자면 컴퓨터와.",
		"invite": "님이 알까기 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 점심 내기 알까기)",
	},
	"augomok": {
		"title": "증목 (증강 오목)", "icon": "🌈", "eyebrow": "VERSUS · AUGMENTED OMOK", "template": "games/augomok_room.html",
		"intro": "오목인데 돌이 내 턴 5번 뒤에 사라져요! 돌을 둘 때마다 포인트(2초 안에 두면 2배)를 모아 증강 카드를 뽑아요 — 일반·희귀·영웅·전설·신화 58종. 혼자면 컴퓨터와.",
		"invite": "님이 증목(증강 오목) 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 신화 뽑으면 이김)",
	},
	"baseball": {
		"title": "숫자 야구", "icon": "⚾", "eyebrow": "VERSUS · NUMBER BASEBALL", "template": "games/baseball_room.html",
		"intro": "서로 비밀 숫자(3·4자리)를 정하고 번갈아 맞혀요. 숫자·자리가 맞으면 S, 숫자만 맞으면 B! 🔍정찰·❌지우개·🎯위치 탐지·✌️더블 찬스·🔀바꿔치기·🌫안개·🛡방패 스킬. 혼자면 컴퓨터와.",
		"invite": "님이 숫자 야구 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 커피 내기 숫자 야구)",
	},
	"magu": {
		"title": "숫자 마구", "icon": "🥎", "eyebrow": "VERSUS · NUMBER MAGU", "template": "games/magu_room.html",
		"intro": "같은 숫자를 여러 번 써도 되는 숫자 야구! 비밀 숫자 3~8자리를 정하고 번갈아 맞혀요. 정답이 111 인데 123 을 부르면 1S 2B. 🔍정찰·🔢개수 세기·❌지우개·🎯위치 탐지·✌️더블 찬스·🔀바꿔치기·🌫안개·🛡방패 스킬. 혼자면 컴퓨터와.",
		"invite": "님이 숫자 마구 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 8자리 맞히면 치킨)",
	},
	"battleship": {
		"title": "함대 격침", "icon": "🏴‍☠️", "eyebrow": "VERSUS · BATTLESHIP", "template": "games/battleship_room.html",
		"intro": "10×10 바다에 배 5척을 숨기고 번갈아 포격! 💥 명중·💦 물기둥·⚓ 침몰. 📡 레이더·💥 일제사격·🌫 연막·🔧 수리·🛡 방패 스킬. 혼자면 컴퓨터와.",
		"invite": "님이 함대 격침 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 해적왕은 나야)",
	},
	"fishing": {
		"title": "낚시 대결", "icon": "🎣", "eyebrow": "VERSUS · FISHING", "template": "games/fishing_room.html",
		"intro": "같은 연못에서 제한 시간 동안 낚시! 입질 순간 챔질, 줄이 안 끊어지게 당겨서 더 무거운 물고기를 잡는 쪽이 승리. 🪱 특제 미끼·🧤 장갑·🪨 돌 던지기·🫧 가짜 입질·🛡 방패 스킬. 혼자면 컴퓨터와.",
		"invite": "님이 낚시 대결 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 월척 내기)",
	},
	"shell": {
		"title": "야바위", "icon": "🥤", "eyebrow": "VERSUS · SHELL GAME", "template": "games/shell_room.html",
		"intro": "사기꾼은 구슬 넣은 자리를 보여 준 뒤 손기술로 섞고(보통·빠르게·번개), 맞히는 사람은 눈으로 따라가다 고르기! 라운드마다 역할을 바꿔요. ✨ 얍! 텔레포트·🌫 연막·⚡ 가속·🌀 회오리·🔍 돋보기·⏪ 되감기·✌️ 두 개 고르기·🛡 방패. 혼자면 컴퓨터와.",
		"invite": "님이 야바위 한 판 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 눈 크게 뜨고)",
	},
	"hideseek": {
		"title": "숨바꼭질", "icon": "🫥", "eyebrow": "VERSUS · HIDE & SEEK", "template": "games/hideseek_room.html",
		"intro": "술래는 1인칭으로 집 안을 돌아다니며 수상한 물건을 쏘고, 숨는 사람은 3인칭으로 집 안의 물건으로 변신해서 숨어요. 진짜 물건을 쏘면 술래 체력이 깎이고, 30초마다 숨은 자리에서 소리가 나요. 2~8명, PC(키보드·마우스)용.",
		"invite": "님이 숨바꼭질 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 점심시간 숨바꼭질)",
	},
	"catchmind": {
		"title": "그림 맞추기", "icon": "🎨", "eyebrow": "VERSUS · DRAW & GUESS", "template": "games/catchmind_room.html",
		"intro": "방을 만들고 링크를 보내면 다 같이 들어와요. 차례대로 한 명이 제시어를 그리고, 나머지는 채팅으로 맞혀요. 빨리 맞힐수록 점수가 커요. (2~10명)",
		"invite": "님이 그림 맞추기 하자고 해요. 링크를 열고 닉네임만 넣으면 바로 같이 할 수 있어요.",
		"placeholder": "방 이름 (예: 금요일 그림 퀴즈)",
	},
}


def _kind(kind):
	if kind not in KINDS:
		raise Http404
	return KINDS[kind]


def _ws_base(request):
	return settings.RELAY_WS_URL or f"{'wss' if request.is_secure() or request.META.get('HTTP_X_FORWARDED_PROTO') == 'https' else 'ws'}://{request.get_host()}"


def _room_path(kind, room):
	return reverse(f"games:{kind}_room", args=[room["id"]]) + f"?t={room['token']}"


def _link(request, kind, room):
	path = _room_path(kind, room)
	if request.get_host().split(":")[0] in {"127.0.0.1", "localhost"}:
		return request.build_absolute_uri(path)
	return settings.SITE_URL.rstrip("/") + path


def lobby(request, kind):
	info = _kind(kind)
	relay_error = None
	try:
		rooms = [r for r in relay_client.list_games() if r.get("kind") == kind]
	except relay_client.RelayError as exc:
		rooms, relay_error = [], str(exc)
	user = request.user
	mine = [r for r in rooms if user.is_authenticated and r.get("owner_id") == user.id]
	open_rooms = [r for r in rooms if r.get("public") and r not in mine]
	for r in mine + open_rooms:
		r["url"] = _room_path(kind, r)
		r["close_url"] = reverse(f"games:{kind}_close", args=[r["id"]])
	return render(request, "games/live_lobby.html", {
		"kind": kind, "info": info, "mine": mine, "open_rooms": open_rooms, "relay_error": relay_error, "max_rooms": MAX_ROOMS_PER_USER,
		"create_url": reverse(f"games:{kind}_create"), "lobby_url": reverse(f"games:{kind}"),
	})


@login_required
@require_POST
def create(request, kind):
	_kind(kind)
	try:
		mine = [r for r in relay_client.list_games() if r.get("owner_id") == request.user.id]
		if len(mine) >= MAX_ROOMS_PER_USER and not request.user.is_superuser:
			messages.error(request, f"방은 {MAX_ROOMS_PER_USER}개까지 열 수 있어요. 안 쓰는 방을 닫아 주세요.")
			return redirect(f"games:{kind}")
		room = relay_client.create_game({
			"kind": kind,
			"title": request.POST.get("title", ""),
			"owner_id": request.user.id,
			"owner": request.user.username,
			"public": request.POST.get("public") == "on",
		})
	except relay_client.RelayError as exc:
		messages.error(request, str(exc))
		return redirect(f"games:{kind}")
	return redirect(_room_path(kind, room))


def room(request, kind, room_id):
	info = _kind(kind)
	try:
		room = relay_client.get_game(room_id)
	except relay_client.RelayError as exc:
		return render(request, info["template"], {"relay_error": str(exc), "kind": kind, "info": info}, status=503)
	token = request.GET.get("t", "")
	if not room or room.get("kind") != kind or not token or not hmac.compare_digest(token, room["token"]):
		raise Http404("방이 없거나 닫혔어요.")
	user = request.user
	return render(request, info["template"], {
		"kind": kind,
		"info": info,
		"room": {k: v for k, v in room.items() if k != "token"},
		"ws_url": f"{_ws_base(request).rstrip('/')}/relay/ws/game/{room_id}?token={token}",
		"share_url": _link(request, kind, room),
		"default_name": user.username if user.is_authenticated else "",
		"is_owner": user.is_authenticated and (room.get("owner_id") == user.id or user.is_superuser),
		"meta": seo.build(f"{info['icon']} {room.get('title') or info['title']} · {info['title']}",
						  f"{room.get('owner') or '누군가'} {info['invite']}",
						  og_cards.image_url("game", kind), path=request.path, noindex=True),  # 초대 링크는 검색에 안 나오게
	})


@login_required
@require_POST
def close(request, kind, room_id):
	_kind(kind)
	try:
		room = relay_client.get_game(room_id)
		if room and (room.get("owner_id") == request.user.id or request.user.is_superuser):
			relay_client.close_game(room_id)
			messages.success(request, "방을 닫았어요.")
	except relay_client.RelayError as exc:
		messages.error(request, str(exc))
	return redirect(f"games:{kind}")
