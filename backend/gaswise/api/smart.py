from fastapi import APIRouter, Depends, HTTPException

from gaswise.api.dependencies import authorize, get_operations, get_services
from gaswise.api.operations import OperationRunner
from gaswise.app.runtime import Services
from gaswise.contracts.offline import OfflineSearchPack
from gaswise.contracts.smart import (
    ProgressiveSearchCancel,
    ProgressiveSearchPoll,
    ProgressiveSearchStart,
    ProgressiveSearchState,
    SmartOfflineRequest,
    SmartPriceRefresh,
    SmartRerank,
    SmartResult,
    SmartRouteRequest,
    SmartSearch,
    SmartStationAdd,
    SmartStationSearch,
    StationSearchResult,
)
from gaswise.domain.ports import (
    InvalidSnapshotSignatureError,
    ProgressiveSearchCapacityExceeded,
    ProviderError,
    SnapshotExpiredError,
)

router = APIRouter()


@router.post("/v1/smart/search-jobs/start", response_model=ProgressiveSearchState, dependencies=[Depends(authorize)])
async def smart_search_job_start(query: ProgressiveSearchStart, *, services: Services = Depends(get_services)):
    if query.calculate_routes and services.smart.demo is None and services.smart.router is None:
        raise HTTPException(503, "smart_routing_not_configured")
    try:
        # The previous job token belongs only to this request, never a signed snapshot.
        search = SmartSearch.model_validate(query.model_dump(exclude={"supersedes"}))
        return await services.smart.start_progressive_search(search, supersedes=query.supersedes)
    except ProgressiveSearchCapacityExceeded as error:
        raise HTTPException(429, str(error)) from None


@router.post("/v1/smart/search-jobs/poll", response_model=ProgressiveSearchState, dependencies=[Depends(authorize)])
async def smart_search_job_poll(query: ProgressiveSearchPoll, *, services: Services = Depends(get_services)):
    state = await services.smart.poll_progressive_search(query.job_id, query.after_revision)
    if state is None:
        raise HTTPException(404, "progressive_search_job_not_found")
    return state


@router.post("/v1/smart/search-jobs/cancel", response_model=ProgressiveSearchState, dependencies=[Depends(authorize)])
async def smart_search_job_cancel(query: ProgressiveSearchCancel, *, services: Services = Depends(get_services)):
    state = await services.smart.cancel_progressive_search(query.job_id)
    if state is None:
        raise HTTPException(404, "progressive_search_job_not_found")
    return state


@router.post("/v1/smart/search", response_model=SmartResult, dependencies=[Depends(authorize)])
async def smart_search(
    query: SmartSearch,
    *,
    services: Services = Depends(get_services),
    operations: OperationRunner = Depends(get_operations),
):
    if query.calculate_routes and services.smart.demo is None and services.smart.router is None:
        raise HTTPException(503, "smart_routing_not_configured")
    return await operations.run(lambda: services.smart.search(query))


@router.post("/v1/smart/routes", response_model=SmartResult, dependencies=[Depends(authorize)])
async def smart_routes(
    query: SmartRouteRequest,
    *,
    services: Services = Depends(get_services),
    operations: OperationRunner = Depends(get_operations),
):
    if services.smart.demo is None and services.smart.router is None:
        raise HTTPException(503, "smart_routing_not_configured")
    return await operations.run(lambda: services.smart.add_routes(query))


@router.post("/v1/smart/rerank", response_model=SmartResult, dependencies=[Depends(authorize)])
async def smart_rerank(query: SmartRerank, *, services: Services = Depends(get_services)):
    try:
        return await services.smart.rerank(query)
    except (InvalidSnapshotSignatureError, SnapshotExpiredError) as error:
        raise HTTPException(409, str(error)) from None
    except ProviderError as error:
        raise HTTPException(409, str(error)) from None
    except ValueError:
        raise HTTPException(422, "invalid_ranking_options_for_snapshot") from None


@router.post("/v1/smart/refresh-prices", response_model=SmartResult, dependencies=[Depends(authorize)])
async def smart_refresh_prices(
    query: SmartPriceRefresh,
    *,
    services: Services = Depends(get_services),
    operations: OperationRunner = Depends(get_operations),
):
    try:
        services.smart.verify(query.snapshot, query.signature)
    except (InvalidSnapshotSignatureError, SnapshotExpiredError) as error:
        raise HTTPException(409, str(error)) from None
    except ProviderError as error:
        raise HTTPException(409, str(error)) from None
    return await operations.run(lambda: services.smart.refresh_prices(query))


async def verified_station_operation(query, services, operations, operation):
    try:
        services.smart.verify(query.snapshot, query.signature)
    except (InvalidSnapshotSignatureError, SnapshotExpiredError) as error:
        raise HTTPException(409, str(error)) from None
    return await operations.run(lambda: operation(query))


@router.post("/v1/smart/stations/search", response_model=StationSearchResult, dependencies=[Depends(authorize)])
async def station_search(query: SmartStationSearch, *, services: Services = Depends(get_services),
                         operations: OperationRunner = Depends(get_operations)):
    return await verified_station_operation(query, services, operations, services.smart.search_stations)


@router.post("/v1/smart/stations/add", response_model=SmartResult, dependencies=[Depends(authorize)])
async def station_add(query: SmartStationAdd, *, services: Services = Depends(get_services),
                      operations: OperationRunner = Depends(get_operations)):
    return await verified_station_operation(query, services, operations, services.smart.add_station)


@router.post("/v1/smart/offline-pack", response_model=OfflineSearchPack, dependencies=[Depends(authorize)])
async def offline_pack(query: SmartOfflineRequest, *, services: Services = Depends(get_services),
                       operations: OperationRunner = Depends(get_operations)):
    return await verified_station_operation(query, services, operations, services.smart.offline_pack)
