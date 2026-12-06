from aiogram import Router
from .priority import router as priority_router
from .actions import router as actions_router
from .items import router as items_router
from .access import router as access_router
from .market import router as market_router
from .forum import router as forum_router

router = Router()
router.include_routers(forum_router, priority_router, access_router, items_router, market_router, actions_router)
