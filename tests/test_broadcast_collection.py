import asyncio
import sys
import types
from copy import deepcopy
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
pyrogram_types.InlineKeyboardButton = Button
pyrogram_types.InlineKeyboardMarkup = Markup
sys.modules.setdefault('pyrogram', pyrogram)
sys.modules.setdefault('pyrogram.types', pyrogram_types)

from bot.services.app_service import AppService
from bot.services.collection_service import CollectionService


class Cursor:
    def __init__(self, docs):
        self.docs = list(docs)
        self._skip = 0
        self._limit = None
    def sort(self, key, direction=1):
        return self
    def batch_size(self, size):
        return self
    def skip(self, n):
        self._skip = n
        return self
    def limit(self, n):
        self._limit = n
        return self
    async def to_list(self, _):
        end = None if self._limit is None else self._skip + self._limit
        return deepcopy(self.docs[self._skip:end])
    def __aiter__(self):
        return self._iterate()
    async def _iterate(self):
        for doc in self.docs:
            yield deepcopy(doc)


class CollectionsRepo:
    def __init__(self, docs):
        self.docs = docs
    async def count_documents(self, query):
        return sum(1 for d in self.docs if all(d.get(k) == v for k, v in query.items()))
    def find(self, query, projection=None):
        matched = [d for d in self.docs if all(d.get(k) == v for k, v in query.items())]
        return Cursor(matched)
    async def find_one(self, query):
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items()):
                return deepcopy(d)
        return None
    async def update_one(self, query, update):
        for d in self.docs:
            if d['_id'] == query['_id'] and 'share_token' not in d:
                d.update(update.get('$set', {}))
                return SimpleNamespace(modified_count=1)
        return SimpleNamespace(modified_count=0)


class CategoriesRepo:
    def __init__(self, docs):
        self.docs = {d['_id']: d for d in docs}
    async def find_one(self, query):
        return deepcopy(self.docs.get(query.get('_id')))


class SavedRepo:
    def __init__(self, docs):
        self.docs = docs
    def find(self, query, projection=None):
        matched = [d for d in self.docs if d['collection_id'] == query['collection_id']]
        return Cursor(matched)
    async def find_one(self, query):
        for d in self.docs:
            if d['collection_id'] == query['collection_id'] and d['user_id'] == query['user_id']:
                return deepcopy(d)
        return None


class UsersRepo:
    def __init__(self, uids):
        self.uids = uids
    def find(self, query, projection=None):
        return Cursor([{'telegram_id': uid} for uid in self.uids])


class AdminSessionsRepo:
    def __init__(self):
        self.docs = []
    async def delete_many(self, query):
        self.docs = [d for d in self.docs if not all(d.get(k) == v for k, v in query.items())]
    async def insert_one(self, doc):
        stored = deepcopy(doc)
        stored['_id'] = f'sess-{len(self.docs)+1}'
        self.docs.append(stored)
        return SimpleNamespace(inserted_id=stored['_id'])
    async def find_one(self, query):
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items()):
                return deepcopy(d)
        return None
    async def delete_one(self, query):
        self.docs = [d for d in self.docs if d.get('_id') != query.get('_id')]


class Telegram:
    def __init__(self):
        self.photos = []
        self.messages = []
    async def send_photo(self, user_id, photo, caption=None, reply_markup=None):
        self.photos.append((user_id, photo, caption, reply_markup))
    async def send_message(self, user_id, text, reply_markup=None, parse_mode=None):
        self.messages.append((user_id, text, reply_markup))


class Message:
    def __init__(self):
        self.photo = None
        self.edited = []
        self.replied_photos = []
        self.replied_texts = []
    async def edit_text(self, text, reply_markup=None):
        self.edited.append((text, reply_markup))
    async def reply_photo(self, photo, caption=None, reply_markup=None):
        self.replied_photos.append((photo, caption, reply_markup))
    async def reply_text(self, text, reply_markup=None):
        self.replied_texts.append((text, reply_markup))


class Query:
    def __init__(self, admin_id):
        self.from_user = SimpleNamespace(id=admin_id)
        self.message = Message()
        self.answers = []
    async def answer(self, text, show_alert=False):
        self.answers.append((text, show_alert))


async def verify():
    collections_docs = [
        {'_id': f'col-{i}', 'title': f'Pack {i}', 'description': f'Desc {i}', 'category_id': 'cat-1',
         'cover_file_id': f'cover-{i}' if i != 9 else None, 'price': 10 + i, 'views': i,
         'unlock_count': i, 'media_count': 5 + i, 'active': True}
        for i in range(10)
    ] + [{'_id': 'col-inactive', 'title': 'Hidden', 'category_id': 'cat-1', 'cover_file_id': 'cover-x', 'price': 5, 'active': False}]

    db = SimpleNamespace(
        collections=CollectionsRepo(collections_docs),
        categories=CategoriesRepo([{'_id': 'cat-1', 'name': 'Anime'}]),
        saved_collections=SavedRepo([{'collection_id': 'col-0', 'user_id': 102}]),
        users=UsersRepo([101, 102, 103]),
        admin_sessions=AdminSessionsRepo(),
        bot_admins=SimpleNamespace(find_one=lambda q: asyncio.sleep(0, result=None)),
    )
    app = Telegram()
    service = object.__new__(AppService)
    service.app = app
    service.db = db
    service.config = SimpleNamespace(admin_ids=frozenset({1}), bot_username='ShizukaTestBot')
    service.collections = CollectionService(db, None)

    # 1. Admin taps Broadcast -> sees both Custom and Collection options
    q = Query(1)
    await service.admin_callback(q, ['broadcast'])
    menu_text, menu_markup = q.message.edited[-1]
    assert 'BROADCAST' in menu_text
    callbacks = [b.callback_data for row in menu_markup.inline_keyboard for b in row]
    assert 'admin:broadcast:custom' in callbacks
    assert 'admin:broadcast:collection:0' in callbacks

    # 2. Admin taps Broadcast Collection -> paginated active collections (8 on page 0, 2 on page 1)
    await service.admin_callback(q, ['broadcast', 'collection', '0'])
    picker_text, picker_markup = q.message.edited[-1]
    assert 'Pack 0' in picker_text and 'Hidden' not in picker_text
    picker_cbs = [b.callback_data for row in picker_markup.inline_keyboard for b in row]
    assert 'admin:broadcast:select:col-0' in picker_cbs
    assert 'admin:broadcast:collection:1' in picker_cbs

    await service.admin_callback(q, ['broadcast', 'collection', '1'])
    _, picker_markup_p1 = q.message.edited[-1]
    p1_cbs = [b.callback_data for row in picker_markup_p1.inline_keyboard for b in row]
    assert 'admin:broadcast:select:col-9' in p1_cbs

    # 3. Admin selects col-0 -> sees collection preview with Start Watching buttons + Confirm prompt
    await service.admin_callback(q, ['broadcast', 'select', 'col-0'])
    assert len(q.message.replied_photos) == 1
    photo, caption, card_markup = q.message.replied_photos[0]
    assert photo == 'cover-0'
    assert 'Pack 0' in caption and 'Anime' in caption
    card_cbs = [b.callback_data for row in card_markup.inline_keyboard for b in row if b.callback_data]
    assert card_cbs == ['nav:prev:col-0', 'col:unlock:col-0', 'nav:next:col-0', 'col:save:col-0', 'menu:categories', 'menu:home']
    share_btn = card_markup.inline_keyboard[1][1]
    assert share_btn.url.startswith('https://t.me/ShizukaTestBot?start=')
    assert len(q.message.replied_texts) == 1
    confirm_text, confirm_markup = q.message.replied_texts[0]
    assert 'Broadcast preview above' in confirm_text
    assert [b.callback_data for b in confirm_markup.inline_keyboard[0]] == ['admin:broadcast_confirm:send', 'admin:broadcast_confirm:cancel']

    # 4. Admin confirms -> all 3 users receive collection photo + Start Watching buttons (user 102 gets Unsave)
    await service.admin_callback(q, ['broadcast_confirm', 'send'])
    assert len(app.photos) == 3
    assert [entry[0] for entry in app.photos] == [101, 102, 103]
    assert app.photos[0][3].inline_keyboard[1][0].text == '🔖 Save'
    assert app.photos[1][3].inline_keyboard[1][0].text == '❌ Unsave'
    assert app.photos[0][3].inline_keyboard[0][1].callback_data == 'col:unlock:col-0'
    assert 'Delivered: 3' in q.message.edited[-1][0]

    # 5. Collection without cover falls back to send_message with Start Watching buttons
    await service.admin_callback(q, ['broadcast', 'select', 'col-9'])
    await service.admin_callback(q, ['broadcast_confirm', 'send'])
    assert len(app.messages) == 3
    assert [entry[0] for entry in app.messages] == [101, 102, 103]
    assert app.messages[0][2].inline_keyboard[0][1].callback_data == 'col:unlock:col-9'

    # 6. /broadcast with no args shows the same Broadcast menu
    cmd_msg = SimpleNamespace(from_user=SimpleNamespace(id=1), command=['broadcast'], replied=[])
    async def reply_text(text, reply_markup=None):
        cmd_msg.replied.append((text, reply_markup))
    cmd_msg.reply_text = reply_text
    await service.broadcast_command(cmd_msg)
    assert len(cmd_msg.replied) == 1
    cmd_cbs = [b.callback_data for row in cmd_msg.replied[0][1].inline_keyboard for b in row]
    assert 'admin:broadcast:collection:0' in cmd_cbs


asyncio.run(verify())
