"""Prevent HTTP and application dependencies from leaking into core packages."""

import ast
import importlib.util
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "gaswise"


@pytest.mark.parametrize(
    "layer, forbidden",
    [
        ("contracts", ("gaswise.api", "gaswise.app", "gaswise.services", "gaswise.providers")),
        ("domain", ("gaswise.api", "gaswise.app", "gaswise.services", "gaswise.providers")),
        ("providers", ("gaswise.api", "gaswise.app", "gaswise.services")),
        # Concrete adapters are wired in gaswise.app; services and HTTP routes see ports only.
        ("services", ("gaswise.api", "gaswise.app", "gaswise.providers")),
        ("api", ("gaswise.providers",)),
    ],
)
def test_dependency_direction(layer, forbidden):
    violations = []
    for path in (PACKAGE / layer).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            elif isinstance(node, ast.Import):
                modules = [item.name for item in node.names]
            else:
                continue
            for module in modules:
                if any(module == prefix or module.startswith(prefix + ".") for prefix in forbidden):
                    violations.append(f"{path.relative_to(PACKAGE)}:{node.lineno}: {module}")
    assert not violations, "Invalid dependency direction:\n" + "\n".join(violations)


def test_project_module_imports_resolve_after_relocation():
    missing = []
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            elif isinstance(node, ast.Import):
                modules = [item.name for item in node.names]
            else:
                continue
            for module in modules:
                if module.startswith("gaswise.") and importlib.util.find_spec(module) is None:
                    missing.append(f"{path.relative_to(PACKAGE)}:{node.lineno}: {module}")
    assert not missing, "Missing project imports:\n" + "\n".join(missing)


def test_all_backend_imports_are_acyclic_and_independent_of_frontend():
    modules = {'.'.join(path.relative_to(PACKAGE.parent).with_suffix('').parts).removesuffix('.__init__'): path
               for path in PACKAGE.rglob('*.py')}
    graph = {module: set() for module in modules}
    for module, path in modules.items():
        for node in ast.walk(ast.parse(path.read_text())):
            targets = []
            if isinstance(node, ast.Import):
                targets = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                target = node.module or ''
                if node.level:
                    package = module if path.name == '__init__.py' else module.rsplit('.', 1)[0]
                    parts = package.split('.')
                    target = '.'.join(parts[:len(parts) - node.level + 1] + ([target] if target else []))
                targets = [target, *(target + '.' + item.name for item in node.names)]
            assert not any(target == 'frontend' or target.startswith('frontend.') for target in targets)
            graph[module].update(target for target in targets if target in modules)
    active, done = set(), set()

    def visit(module, path):
        assert module not in active, 'Circular backend import: ' + ' -> '.join([*path, module])
        if module in done:
            return
        active.add(module)
        for target in graph[module]:
            visit(target, [*path, module])
        active.remove(module)
        done.add(module)
    for module in graph:
        visit(module, [])


# Architecture V2 §3.3. Existing legacy layers retain their direction checks above.
QUERIES = {"types", "queries"}
INGESTION = {"types", "commands"}
PUBLIC_EDGES = {
    "stations": {},
    "vehicles": {},
    "trips": {},
    "pricing": {"stations": QUERIES},
    "recommendation": {"pricing": {"types"}, "trips": {"types"}, "vehicles": {"types"}},
    "parts": {"vehicles": QUERIES},
    "alerts": {"pricing": QUERIES, "stations": QUERIES},
    "acquisition": {"pricing": INGESTION, "stations": INGESTION},
}
LEGACY = {"api", "services", "providers", "domain"}
# Remove each bridge when its policy or legacy import path moves.
LEGACY_EXCEPTIONS = {
    # V2-06 compatibility facades, existing DTOs and shared error types.
    *((f"domain.vehicles.{name}", f"modules.vehicles.domain.{name}")
      for name in ("fuel_policy", "listings", "matching", "requirements", "specification_assessment")),
    *((f"services.vehicles.{name}", f"modules.vehicles.application.{name}")
      for name in ("selection", "vin_selection", "plate_selection", "fuel_assessment", "popular_cache")),
    ("services.pricing.alerts", "modules.alerts.application.alerts"),
    ("domain.pricing.alerts", "modules.alerts.domain.policy"),
    ("providers.storage.alerts", "modules.alerts.adapters.postgres.AlertRepository"),
    ("providers.storage.vehicles", "modules.vehicles.adapters.postgres.VehicleRepository"),
    *((f"modules.vehicles.{name}", "domain.ports.ProviderError")
      for name in ("application.fuel_assessment", "application.plate_selection", "application.selection",
                   "application.vin_selection", "domain.fuel_policy", "domain.listings")),
    *((f"modules.vehicles.application.{name}", "domain.ports.UnsupportedPowertrainError")
      for name in ("selection", "vin_selection")),
    ("modules.vehicles.domain.listings", "domain.validation.urls.validate_hertz_listing_url"),
    *((f"modules.vehicles.{name}", f"contracts.vehicles.{model}")
      for name, models in {
          "application.fuel_assessment": ("FuelAssessment", "FuelSpecificationEvidence", "VinRequest"),
          "application.plate_selection": ("PlateResolution", "VinResolution"),
          "application.selection": ("VehicleChoice", "VehicleResolution"),
          "application.vin_selection": ("VehicleChoice", "VinResolution"),
          "domain.specification_assessment": ("FuelSpecificationEvidence",),
          "domain.requirements": ("VehicleFuelRecommendation",),
      }.items() for model in models),
    ("modules.alerts.application.alerts", "domain.ports.PushDeliveryError"),
    ("modules.alerts.application.alerts", "domain.ports.PushEndpointGone"),
    ("modules.parts.domain.fitment", "contracts.parts.PartsCrossCheck"),
    *((f"providers.parts.{name}", "modules.parts.public.queries") for name in ("fitment", "mann", "product")),
    ("providers.parts.fitment", "modules.parts.adapters.mann"),
    ("providers.parts.mann", "modules.parts.adapters.mann"),
    ("providers.parts.product", "modules.parts.adapters.product"),
    ("workflows.smart_search.collect", "domain.ports.SmartRoutingNotConfiguredError"),
    ("workflows.smart_search.collect", "domain.ports.VehicleCatalogNotConfiguredError"),
    ("workflows.smart_search.pipeline", "domain.ports.ProviderError"),
    ("workflows.smart_search.pipeline", "domain.pricing.offline.comparison_orderings"),
    # V2-05 retains the existing result schemas and pricing evidence until their adapters move.
    *(("modules.recommendation.domain.ranking", f"contracts.search.{name}")
      for name in ("BreakEven", "Decision", "PriceComparison", "RankedStation", "StrategyRecommendation", "TopTierPreference")),
    *(("modules.recommendation.domain.ranking", f"domain.pricing.comparison.{name}")
      for name in ("cashback_rate", "comparable_prices", "comparison_price", "matches_brand", "net_purchase_price")),
    *(("modules.recommendation.domain.fuel", target)
      for target in ("contracts.common.Route", "contracts.search.Search", "contracts.search.FuelModelInfo")),
    ("modules.trips.domain.route_estimates", "contracts.common.Route"),
    *((f"domain.pricing.{name}", "modules.recommendation.public.queries")
      for name in ("fuel", "ranking", "top_tier")),
    ("domain.pricing.route_estimates", "modules.trips.public.queries"),
    ("providers.storage.pricing", "modules.pricing.adapters.pricing.PricingRepository"),
    *(("providers.storage.inventory", f"modules.stations.adapters.inventory.{name}")
      for name in ("StationInventory", "station_attributes", "station_checked_at", "station_metadata")),
    ("domain.pricing.cache_port", "modules.acquisition.public.commands.AcquisitionStore"),
    ("providers.storage.warm_queries", "modules.acquisition.public.types.DemandCell"),
    ("services.pricing.demand_refresh", "modules.acquisition.public.types.DemandCell"),
    ("services.pricing.demand_refresh", "modules.acquisition.application.demand_refresh.DemandQueryRefreshWorker"),
    ("services.pricing.inventory_patrol", "modules.acquisition.application.inventory_patrol.InventoryPatrolWorker"),
    ("services.pricing.base_collection", "modules.acquisition.application.base_collection.BaseCollectionWorker"),
    ("services.pricing.base_collection", "modules.acquisition.application.base_collection.CollectionJob"),
    ("infrastructure.provider_runtime.postgres", "domain.pricing.cache_policy.prune_quotes"),
    ("infrastructure.provider_runtime.postgres", "domain.pricing.cache_port.CachedQuery"),
    ("infrastructure.provider_runtime.postgres", "domain.pricing.daily_ramp.reviewed_limit"),
}


def allowed_edge(source: str, target: str) -> bool:
    root, owner, layer, surface, *_ = (source + "....").split(".")
    dest, peer, section, name, *_ = (target + "....").split(".")
    if root == "app" or (source, target) in LEGACY_EXCEPTIONS:
        return True
    if root in {"infrastructure", "shared", "workflows", "modules"}:
        if dest in LEGACY:
            return False
        if dest in {"app", "main"}:
            return False
        if root != "workflows" and dest == "workflows":
            return False
    if root == "modules":
        if dest == "contracts":
            return layer == "api"
        if layer == "domain" and dest == "infrastructure":
            return False
    if dest != "modules":
        return True
    if root == "modules" and owner == peer:
        if layer in {"domain", "public"}:
            return section == "domain" or (section == "public" and name == "types")
        return True
    if section != "public" or peer not in PUBLIC_EDGES:
        return False
    if root == "workflows":
        return name in {"types", "queries", "commands"}
    if root != "modules" or (layer in {"domain", "public"} and name != "types"):
        return False
    return name in PUBLIC_EDGES.get(owner, {}).get(peer, set())


def project_imports(source: str, code: str):
    package = "gaswise." + source.rpartition(".")[0]
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.ImportFrom):
            base = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            targets = [f"{base}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        else:
            continue
        for target in targets:
            if target.startswith("gaswise."):
                yield node.lineno, target.removeprefix("gaswise.")


def test_v2_boundaries():
    violations = []
    used = set()
    for owner in PUBLIC_EDGES:
        for name in ("types", "queries", "commands"):
            assert (PACKAGE / "modules" / owner / "public" / f"{name}.py").is_file()
    for path in PACKAGE.rglob("*.py"):
        source = ".".join(path.relative_to(PACKAGE).with_suffix("").parts)
        if source.startswith("modules.") and source != "modules.__init__":
            assert source.split(".")[1] in PUBLIC_EDGES, source
        for line, target in project_imports(source, path.read_text()):
            if not allowed_edge(source, target):
                violations.append(f"{source}:{line} -> {target}")
            used.add((source, target))
    assert not violations, "\n".join(violations)
    assert not LEGACY_EXCEPTIONS - used


@pytest.mark.parametrize("source, statement, expected", [
    ("modules.pricing.application.read", "from gaswise.modules.stations.public import queries", True),
    ("modules.pricing.application.read", "import gaswise.modules.trips.public.types", False),
    ("modules.pricing.domain.cost", "from ..application import read", False),
    ("modules.pricing.domain.cost", "from ...stations.public.queries import Lookup", False),
    ("modules.pricing.public.types", "from ..adapters import db", False),
    ("infrastructure.db", "from gaswise import modules", False),
    ("workflows.search", "from gaswise.modules.pricing.domain import cost", False),
    ("modules.acquisition.application.run", "from ...pricing.public.commands import Ingest", True),
    ("modules.recommendation.domain.rank", "from ...pricing.public.types import Quote", True),
])
def test_v2_local_imports(source, statement, expected):
    [(line, target)] = project_imports(source, f"def run():\n    {statement}")
    assert line == 2
    assert allowed_edge(source, target) is expected


def test_storage_facade_only_delegates_and_cache_calls_are_explicit():
    facade = PACKAGE / "providers/storage/postgres.py"
    for node in ast.walk(ast.parse(facade.read_text())):
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"execute", "executemany", "fetch", "fetchval", "fetchrow"}, node.lineno
    for folder in ("api", "services"):
        for path in (PACKAGE / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Attribute):
                    assert node.attr != "_db", f"{path}:{node.lineno}"
