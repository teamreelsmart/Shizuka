import asyncio
import re
import sys
import types
from types import SimpleNamespace

errors = types.ModuleType('pymongo.errors')
class DuplicateKeyError(Exception): pass
errors.DuplicateKeyError = DuplicateKeyError
pymongo = types.ModuleType('pymongo'); pymongo.__path__ = []
sys.modules.setdefault('pymongo', pymongo)
sys.modules.setdefault('pymongo.errors', errors)

bson = types.ModuleType('bson')
bson.ObjectId = lambda value: value
sys.modules.setdefault('bson', bson)

pyrogram = types.ModuleType('pyrogram'); pyrogram.__path__ = []
pyrogram_types = types.ModuleType('pyrogram.types')
class Button:
    def __init__(self, text, callback_data=None, url=None):
        self.text, self.callback_data, self.url = text, callback_data, url
class Markup:
    def __init__(self, inline_keyboard): self.inline_keyboard = inline_keyboard
class BotCommand:
    def __init__(self, command, description):
        self.command, self.description = command, description
class BotCommandScopeDefault:
    pass
pyrogram_types.InlineKeyboardButton = Button
pyrogram_types.InlineKeyboardMarkup = Markup
pyrogram_types.BotCommand = BotCommand
pyrogram_types.BotCommandScopeDefault = BotCommandScopeDefault
sys.modules.setdefault('pyrogram', pyrogram)
sys.modules.setdefault('pyrogram.types', pyrogram_types)

from bot.keyboards.admin import main as admin_kb
from bot.services.app_service import AppService, BOT_COMMANDS


class Telegram:
    def __init__(self):
        self.calls = []
    async def set_bot_commands(self, commands, scope=None):
        self.calls.append((commands, scope))


class Message:
    def __init__(self):
        self.photo = None
        self.edited = []
    async def edit_text(self, text, reply_markup=None):
        self.edited.append((text, reply_markup))


class Query:
    def __init__(self, user_id):
        self.from_user = SimpleNamespace(id=user_id)
        self.message = Message()
        self.answers = []
    async def answer(self, text, show_alert=False):
        self.answers.append((text, show_alert))


async def verify():
    # 1. Admin panel keyboard includes "Update Command" button
    kb = admin_kb()
    buttons = [b for row in kb.inline_keyboard for b in row]
    cmd_btn = next((b for b in buttons if b.callback_data == 'admin:commands'), None)
    assert cmd_btn is not None and 'Update Command' in cmd_btn.text

    # 2. All BOT_COMMANDS satisfy Telegram's command/description constraints
    assert len(BOT_COMMANDS) == 18
    names = [cmd for cmd, _ in BOT_COMMANDS]
    for expected in ('start', 'checkin', 'cancel', 'admin', 'broadcast', 'restart',
                     'newcollection', 'newbatchcollection', 'finishcollection',
                     'listcollections', 'newcategory', 'listcategories',
                     'newshortener', 'set', 'ban', 'unban', 'tokens', 'buttonstyles'):
        assert expected in names
    for cmd, desc in BOT_COMMANDS:
        assert re.fullmatch(r'[a-z0-9_]{1,32}', cmd), f'invalid command: {cmd}'
        assert 1 <= len(desc) <= 256, f'invalid description length for {cmd}'

    app = Telegram()
    db = SimpleNamespace(bot_admins=SimpleNamespace(find_one=lambda q: asyncio.sleep(0, result=None)))
    service = object.__new__(AppService)
    service.app = app
    service.db = db
    service.config = SimpleNamespace(admin_ids=frozenset({1}))

    # 3. Non-admin cannot trigger command update
    non_admin = Query(999)
    await service.admin_callback(non_admin, ['commands'])
    assert non_admin.answers == [('Unauthorized.', True)]
    assert app.calls == []

    # 4. Admin triggers command update -> sets global BotCommandScopeDefault commands and renders list
    admin_q = Query(1)
    await service.admin_callback(admin_q, ['commands'])
    assert len(app.calls) == 1
    sent_commands, sent_scope = app.calls[0]
    assert isinstance(sent_scope, BotCommandScopeDefault)
    assert [(c.command, c.description) for c in sent_commands] == list(BOT_COMMANDS)

    edited_text, edited_markup = admin_q.message.edited[-1]
    assert 'Bot Commands Updated (18)' in edited_text
    assert '/start' in edited_text and '/admin' in edited_text and '/broadcast' in edited_text
    edited_cbs = [b.callback_data for row in edited_markup.inline_keyboard for b in row]
    assert edited_cbs == ['admin:commands', 'admin:home']


asyncio.run(verify())
