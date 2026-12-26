import pytest

from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import AdapterStatus, SourceRegistration
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.manual import ManualOpportunitySourceAdapter
from app.services.source_registry import SourceRegistry


@pytest.fixture
def registry():
    return SourceRegistry()


def test_register_and_lookup_adapter(registry):
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_openai",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )

    reg = registry.register(adapter)

    assert reg.source_name == "greenhouse_openai"
    assert reg.source_type == SourceType.COMPANY_WEBSITE
    assert reg.status == AdapterStatus.ENABLED
    assert reg.enabled

    # Lookup
    found_adapter = registry.get("greenhouse_openai")
    assert found_adapter is adapter

    found_reg = registry.get_registration("greenhouse_openai")
    assert found_reg == reg


def test_duplicate_registration_rejected(registry):
    adapter1 = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_stripe",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )
    adapter2 = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_stripe",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )

    registry.register(adapter1)

    with pytest.raises(ValueError, match="already registered"):
        registry.register(adapter2)


def test_multiple_adapter_instances_coexist(registry):
    adapter_stripe = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_stripe",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )
    adapter_openai = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_openai",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )

    registry.register(adapter_stripe)
    registry.register(adapter_openai)

    all_adapters = registry.list_all()
    assert len(all_adapters) == 2
    assert registry.get("greenhouse_stripe") is adapter_stripe
    assert registry.get("greenhouse_openai") is adapter_openai


def test_enable_disable_and_list_enabled(registry):
    adapter1 = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="source_a",
            source_type=SourceType.COMPANY_WEBSITE,
            enabled=True,
        )
    )
    adapter2 = ManualOpportunitySourceAdapter(
        config=SourceAdapterConfig(
            source_name="source_b",
            source_type=SourceType.MANUAL,
            enabled=False,
        )
    )

    registry.register(adapter1)
    registry.register(adapter2)

    enabled_adapters = registry.list_enabled()
    assert len(enabled_adapters) == 1
    assert enabled_adapters[0].source_name == "source_a"

    # Disable source_a
    reg_a = registry.disable("source_a")
    assert not reg_a.enabled
    assert reg_a.status == AdapterStatus.DISABLED
    assert len(registry.list_enabled()) == 0

    # Enable source_b
    reg_b = registry.enable("source_b")
    assert reg_b.enabled
    assert reg_b.status == AdapterStatus.ENABLED
    assert len(registry.list_enabled()) == 1
    assert registry.list_enabled()[0].source_name == "source_b"


def test_unregister_adapter(registry):
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="source_temp",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )
    registry.register(adapter)
    assert registry.get("source_temp") is not None

    removed = registry.unregister("source_temp")
    assert removed
    assert registry.get("source_temp") is None
    assert registry.get_registration("source_temp") is None

    # Unregister unknown returns False
    assert not registry.unregister("unknown_source")


def test_set_status_transitions(registry):
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="source_health",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )
    registry.register(adapter)

    # Transition to HEALTHY
    reg = registry.set_status("source_health", AdapterStatus.HEALTHY)
    assert reg.status == AdapterStatus.HEALTHY
    assert reg.enabled  # Remains enabled!

    # Transition to DEGRADED
    reg = registry.set_status("source_health", AdapterStatus.DEGRADED)
    assert reg.status == AdapterStatus.DEGRADED

    # Transition to UNAVAILABLE
    reg = registry.set_status("source_health", AdapterStatus.UNAVAILABLE)
    assert reg.status == AdapterStatus.UNAVAILABLE


def test_unknown_source_operations_fail_deterministically(registry):
    with pytest.raises(KeyError, match="not registered"):
        registry.set_status("unknown_source", AdapterStatus.HEALTHY)

    with pytest.raises(KeyError, match="not registered"):
        registry.enable("unknown_source")

    with pytest.raises(KeyError, match="not registered"):
        registry.disable("unknown_source")


def test_registry_does_not_expose_mutable_internal_state(registry):
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="source_sec",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )
    registry.register(adapter)

    all_adapters = registry.list_all()
    assert isinstance(all_adapters, tuple)

    registrations = registry.list_registrations()
    assert isinstance(registrations, tuple)

    enabled = registry.list_enabled()
    assert isinstance(enabled, tuple)


def test_source_type_and_source_name_remain_separate(registry):
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="custom_greenhouse_portal",
            source_type=SourceType.COMPANY_WEBSITE,
        )
    )
    reg = registry.register(adapter)

    assert reg.source_name == "custom_greenhouse_portal"
    assert reg.source_type == SourceType.COMPANY_WEBSITE
    assert reg.source_name != reg.source_type.value


def test_registry_contains_no_decision_logic(registry):
    forbidden_methods = [
        "score",
        "recommend",
        "evaluate",
        "evaluate_scope",
        "deduplicate",
        "select_queue",
        "fetch",
        "assess_adaptive",
    ]
    for method in forbidden_methods:
        assert not hasattr(registry, method), f"Registry contains forbidden method: {method}"
