"""Create disposable users and operational fixtures for browser E2E tests."""
from datetime import timedelta
import os

from django.conf import settings
from django.db import connection
from django.utils import timezone

from accounts.models import User
from fleet.models import Device
from organizations.financial import create_installment_plan
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

if os.environ.get("SANA_E2E_ALLOW_SEED") != "1":
    raise RuntimeError("E2E seed refused: explicit SANA_E2E_ALLOW_SEED=1 is required.")
if connection.settings_dict["NAME"] != "sana_e2e" or not settings.DEBUG:
    raise RuntimeError("E2E seed is restricted to the disposable DEBUG sana_e2e database.")

E2E_PASSWORD = "E2E-Test-Only-Password-123!"
today = timezone.localdate()

organization = Organization.objects.create(
    name="SANA E2E Organization",
    code="SANA-E2E-ORG",
    # This fixture is used by the E2E watcher lifecycle scenario. New
    # customers otherwise remain opted out by default.
    map_matching_enabled=True,
)
branch = Branch.objects.create(
    organization=organization,
    name="SANA E2E Branch",
    code="SANA-E2E-BRANCH",
)
wizard_organization = Organization.objects.create(
    name="SANA E2E Wizard Organization",
    code="SANA-E2E-WIZARD-ORG",
)

site_admin = User.objects.create_user(
    username="e2e-site-admin", password=E2E_PASSWORD,
    role="site_admin", account_type="admin",
    first_name="E2E", last_name="Site Admin",
)
User.objects.create_user(
    username="e2e-main-user", password=E2E_PASSWORD,
    role="main_user", account_type="organization", organization=organization,
    first_name="E2E", last_name="Company Manager",
)
User.objects.create_user(
    username="e2e-wizard-main-user", password=E2E_PASSWORD,
    role="main_user", account_type="organization", organization=wizard_organization,
    first_name="E2E", last_name="Wizard Company Manager", mobile="09120000103",
)
User.objects.create_user(
    username="e2e-branch-manager", password=E2E_PASSWORD,
    role="branch_manager", account_type="organization", branch=branch,
    first_name="E2E", last_name="Branch Manager",
)
personal_user = User.objects.create_user(
    username="e2e-personal-user", password=E2E_PASSWORD,
    role="personal_user", account_type="personal",
    first_name="E2E", last_name="Personal Customer",
)

organization_subscription = Subscription.objects.create(
    contract_number="SANA-E2E-ORG-CONTRACT",
    customer_type="organization",
    organization=organization,
    start_date=today - timedelta(days=1),
    end_date=today + timedelta(days=30),
    status="active",
    price=1000000,
)
Subscription.objects.create(
    contract_number="SANA-E2E-PERSONAL-CONTRACT",
    customer_type="personal",
    user=personal_user,
    start_date=today - timedelta(days=1),
    end_date=today + timedelta(days=30),
    status="active",
    price=1000000,
)

# Deterministic fixtures exercise the contract lifecycle without a live Traccar.
contract_device = Device.objects.create(
    imei="860000000000101",
    organization=organization,
    management_status="installed",
)
Device.objects.create(
    imei="860000000000102",
    organization=organization,
    management_status="warehouse",
)
# A separate warehouse unit is reserved for the real UI contract-wizard flow.
Device.objects.create(
    imei="860000000000103",
    organization=wizard_organization,
    management_status="warehouse",
)
SubscriptionDevice.objects.create(
    subscription=organization_subscription,
    device=contract_device,
    start_date=organization_subscription.start_date,
    end_date=organization_subscription.end_date,
)
create_installment_plan(
    organization_subscription,
    {
        "installment_count": 2,
        "interval_months": 1,
        "calculation_mode": "equal",
        "scheduled_amount": 1000000,
        "first_due_date": today - timedelta(days=1),
        "surplus_policy": "credit",
    },
    created_by=site_admin,
)

print("Created disposable SANA E2E users, contracts, devices, and installment plan.")
