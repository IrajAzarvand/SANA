"""Create disposable users and contracts for browser E2E tests.

Run only against the dedicated CI database:
    python manage.py shell < scripts/seed_e2e_users.py
"""
from datetime import timedelta
import os

from django.conf import settings
from django.db import connection
from django.utils import timezone

from accounts.models import User
from organizations.models import Branch, Organization, Subscription

if os.environ.get("SANA_E2E_ALLOW_SEED") != "1":
    raise RuntimeError("E2E seed refused: explicit SANA_E2E_ALLOW_SEED=1 is required.")
if connection.settings_dict["NAME"] != "sana_e2e" or not settings.DEBUG:
    raise RuntimeError("E2E seed is restricted to the disposable DEBUG sana_e2e database.")

E2E_PASSWORD = "E2E-Test-Only-Password-123!"
today = timezone.localdate()

organization = Organization.objects.create(
    name="SANA E2E Organization",
    code="SANA-E2E-ORG",
)
branch = Branch.objects.create(
    organization=organization,
    name="SANA E2E Branch",
    code="SANA-E2E-BRANCH",
)

site_admin = User.objects.create_user(
    username="e2e-site-admin",
    password=E2E_PASSWORD,
    role="site_admin",
    account_type="admin",
    first_name="E2E",
    last_name="Site Admin",
)
main_user = User.objects.create_user(
    username="e2e-main-user",
    password=E2E_PASSWORD,
    role="main_user",
    account_type="organization",
    organization=organization,
    first_name="E2E",
    last_name="Company Manager",
)
branch_manager = User.objects.create_user(
    username="e2e-branch-manager",
    password=E2E_PASSWORD,
    role="branch_manager",
    account_type="organization",
    branch=branch,
    first_name="E2E",
    last_name="Branch Manager",
)
personal_user = User.objects.create_user(
    username="e2e-personal-user",
    password=E2E_PASSWORD,
    role="personal_user",
    account_type="personal",
    first_name="E2E",
    last_name="Personal Customer",
)

Subscription.objects.create(
    contract_number="SANA-E2E-ORG-CONTRACT",
    customer_type="organization",
    organization=organization,
    start_date=today - timedelta(days=1),
    end_date=today + timedelta(days=30),
    status="active",
)
Subscription.objects.create(
    contract_number="SANA-E2E-PERSONAL-CONTRACT",
    customer_type="personal",
    user=personal_user,
    start_date=today - timedelta(days=1),
    end_date=today + timedelta(days=30),
    status="active",
)

print("Created disposable SANA E2E users and active test contracts.")
