from fastapi import APIRouter

from domain import case_routes, material_routes, recheck_routes

router = APIRouter()
router.include_router(material_routes.router)
router.include_router(case_routes.router)
router.include_router(recheck_routes.router)
