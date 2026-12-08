from fastapi import APIRouter
from domain import check_routes, setup_routes

router = APIRouter()
router.include_router(setup_routes.router)
router.include_router(check_routes.router)
