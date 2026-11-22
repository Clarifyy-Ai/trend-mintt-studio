"""Spend and content gates. The transport is not called until both checks pass."""

from __future__ import annotations

import threading

from tmi import budgets
from tmi.config import Settings
from tmi.db import Database
from tmi.errors import ApprovalRequired, BudgetExceeded, ProviderModeError


class Gate:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self._lock = threading.Lock()
        self._metered_owners: dict[str, str] = {}

    def record_mock(self, *, episode_id: str, provider: str, operation: str, note: str) -> None:
        self.db.add_ledger(
            episode_id=episode_id,
            provider=provider,
            operation=operation,
            estimated_usd=0.0,
            actual_usd=0.0,
            mock=True,
            approval_id="",
            note=note,
        )

    def request_spend(self, *, provider: str, operation: str, amount_usd: float, episode_id: str = "", note: str = "") -> dict:
        return self.db.request_approval(
            kind="spend",
            provider=provider,
            operation=operation,
            amount_usd=amount_usd,
            episode_id=episode_id,
            note=note or "Safety estimate. Not a vendor invoice.",
            status="pending",
        )

    def grant(self, approval_id: str) -> None:
        row = self.db.get_approval(approval_id)
        if not row:
            raise ApprovalRequired(f"Unknown approval {approval_id}")
        self.db.set_approval_status(approval_id, "granted")

    def deny(self, approval_id: str) -> None:
        row = self.db.get_approval(approval_id)
        if not row:
            raise ApprovalRequired(f"Unknown approval {approval_id}")
        self.db.set_approval_status(approval_id, "denied")

    def grant_content(self, episode_id: str, stage: str, note: str) -> dict:
        return self.db.request_approval(
            kind="content",
            episode_id=episode_id,
            stage=stage,
            amount_usd=0,
            note=note,
            status="granted",
        )

    def content_granted(self, episode_id: str, stage: str) -> dict | None:
        return self.db.granted_content(episode_id, stage)

    def require_content(self, episode_id: str, stage: str) -> dict:
        row = self.content_granted(episode_id, stage)
        if not row:
            raise ApprovalRequired(
                f"Stage '{stage}' on episode '{episode_id}' has no granted content approval. "
                "Encoding did not start."
            )
        return row

    def run_free(self, *, provider: str, operation: str, episode_id: str = "", call, note: str = ""):
        """Run a zero-cost local call (e.g. Ollama): no approval, recorded in the ledger at $0."""
        try:
            result = call()
        except Exception:
            self.db.add_ledger(episode_id=episode_id, provider=provider, operation=operation,
                               estimated_usd=0.0, actual_usd=0.0, mock=False, approval_id="",
                               note="Local call failed. No charge.")
            raise
        self.db.add_ledger(episode_id=episode_id, provider=provider, operation=operation,
                           estimated_usd=0.0, actual_usd=0.0, mock=False, approval_id="",
                           note=note or "Local model call. No charge.")
        return result

    def run_metered(self, *, provider: str, operation: str, estimate_usd: float, approval_id: str,
                    used_usd: float, run_id: str, call):
        """One call charged against a granted approval's cap without consuming it.

        Used by the multi-step chat agent: one owner-approved cap covers several
        model turns. The caller consumes the approval when the run ends.
        """
        if self.settings.provider_mode != "live":
            raise ProviderModeError(f"Refusing {provider}.{operation}: provider mode is not live. No request was sent.")
        if not run_id or not approval_id or estimate_usd <= 0:
            raise ApprovalRequired(f"Refusing {provider}.{operation}: invalid run or approval. No request was sent.")
        with self._lock:
            approval = self.db.get_approval(approval_id) if approval_id else None
            if (not approval or approval["status"] != "granted" or approval["kind"] != "spend"
                    or approval["provider"] != provider
                    or approval["operation"] != operation):
                raise ApprovalRequired(f"Refusing {provider}.{operation}: no granted approval. No request was sent.")
            recorded = [item for item in self.db.ledger() if item["approval_id"] == approval_id and not item["mock"]]
            prior_owner = self._metered_owners.get(approval_id)
            if prior_owner and prior_owner != run_id:
                raise ApprovalRequired(f"Refusing {provider}.{operation}: approval belongs to another run. No request was sent.")
            if any(f"run:{run_id}" not in (item.get("note") or "") for item in recorded):
                raise ApprovalRequired(f"Refusing {provider}.{operation}: approval was already used by another run. No request was sent.")
            charged = sum(float(item["actual_usd"] if item["actual_usd"] is not None else item["estimated_usd"] or 0)
                          for item in recorded)
            if charged + estimate_usd - float(approval["amount_usd"] or 0) > 1e-9:
                raise BudgetExceeded(f"Refusing {provider}.{operation}: the approved cap is used up. No request was sent.")
            if self.db.spent_usd() + estimate_usd - self.settings.budget_usd > 1e-9:
                raise BudgetExceeded(f"Refusing {provider}.{operation}: budget exceeded. No request was sent.")
            budgets.check(self.settings, self.db, provider=provider, operation=operation,
                          estimate_usd=estimate_usd, task_id=budgets.task_of(approval, approval_id),
                          exclude_approval=approval_id, task_extra_usd=charged)
            self._metered_owners[approval_id] = run_id
            reservation_id = self.db.add_ledger(
                episode_id="", provider=provider, operation=operation,
                estimated_usd=estimate_usd, actual_usd=None, mock=False,
                approval_id=approval_id, note=f"run:{run_id}; call reserved before transport; vendor charge unknown")
        try:
            result = call()
        except Exception:
            with self._lock:
                self.db.update_ledger_entry(
                    reservation_id, actual_usd=None,
                    note=f"run:{run_id}; call raised after gate opened; vendor charge unknown")
                self.db.set_approval_status(approval_id, "consumed")
            raise
        actual = estimate_usd
        if isinstance(result, dict) and result.get("actual_usd") is not None:
            actual = float(result["actual_usd"])
        with self._lock:
            self.db.update_ledger_entry(
                reservation_id, actual_usd=actual,
                note=f"run:{run_id}; model turn within approved cap")
        return result

    def run_paid(self, *, provider: str, operation: str, estimate_usd: float, approval_id: str, episode_id: str, call):
        """Run call() only after mode, approval, and budget checks. call() performs HTTP."""
        if self.settings.provider_mode != "live":
            raise ProviderModeError(
                f"Refusing {provider}.{operation}: provider mode is '{self.settings.provider_mode}'. "
                "No request was sent."
            )
        with self._lock:
            if not approval_id:
                raise ApprovalRequired(
                    f"Refusing {provider}.{operation}: no approval id. No request was sent."
                )
            approval = self.db.get_approval(approval_id)
            if not approval or approval["status"] != "granted" or approval["kind"] != "spend":
                raise ApprovalRequired(
                    f"Refusing {provider}.{operation}: approval is missing or not a granted spend. "
                    "No request was sent."
                )
            if approval["provider"] != provider:
                raise ApprovalRequired(
                    f"Refusing {provider}.{operation}: approval is for {approval['provider']}. "
                    "No request was sent."
                )
            if approval["operation"] != operation:
                raise ApprovalRequired(
                    f"Refusing {provider}.{operation}: approval is for {approval['operation']}. "
                    "No request was sent."
                )
            if approval["episode_id"] != episode_id:
                raise ApprovalRequired(
                    f"Refusing {provider}.{operation}: approval belongs to a different episode. "
                    "No request was sent."
                )
            allowed = float(approval["amount_usd"] or 0)
            if estimate_usd - allowed > 1e-9:
                raise BudgetExceeded(
                    f"Refusing {provider}.{operation}: estimate ${estimate_usd:.4f} "
                    f"exceeds approval ${allowed:.4f}. No request was sent."
                )
            spent = self.db.spent_usd()
            if spent + estimate_usd - self.settings.budget_usd > 1e-9:
                raise BudgetExceeded(
                    f"Refusing {provider}.{operation}: spent ${spent:.4f} + estimate "
                    f"${estimate_usd:.4f} exceeds budget ${self.settings.budget_usd:.4f}. "
                    "No request was sent."
                )
            budgets.check(self.settings, self.db, provider=provider, operation=operation,
                          estimate_usd=estimate_usd, episode_id=episode_id,
                          task_id=budgets.task_of(approval, approval_id), exclude_approval=approval_id)
            try:
                result = call()
            except Exception:
                self.db.add_ledger(
                    episode_id=episode_id,
                    provider=provider,
                    operation=operation,
                    estimated_usd=estimate_usd,
                    actual_usd=None,
                    mock=False,
                    approval_id=approval_id,
                    note="Call raised after the gate opened. Vendor charge is unknown. No result was invented.",
                )
                # A provider may have charged before the error reached us. Never
                # let a failed batch reuse the same approval for another call.
                self.db.set_approval_status(approval_id, "consumed")
                raise
            actual = estimate_usd
            note = "Charged the pre-approved safety estimate. Replace with vendor usage when the body includes it."
            if isinstance(result, dict) and result.get("actual_usd") is not None:
                actual = float(result["actual_usd"])
                note = "Actual USD taken from the provider usage fields."
            self.db.add_ledger(
                episode_id=episode_id,
                provider=provider,
                operation=operation,
                estimated_usd=estimate_usd,
                actual_usd=actual,
                mock=False,
                approval_id=approval_id,
                note=note,
            )
            self.db.set_approval_status(approval_id, "consumed")
            return result
