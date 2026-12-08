from fastapi import APIRouter
from domain import check_routes, shift_routes, setup_routes

router = APIRouter()
router.include_router(setup_routes.router)
router.include_router(check_routes.router)

# The shift batch resource is reachable under the canonical /shifts path and
# the vocabulary aliases used by the screen-board script.
for shift_prefix in ("/shifts", "/screen-shifts", "/shift-batches",
                     "/screen-batches", "/batches"):
    router.include_router(shift_routes.router, prefix=shift_prefix)
