# Procurement Approval Thresholds and HITL Escalation Matrix

**Document owner:** Contoso Logistics Procurement Governance  
**Applies to:** Purchase orders, spot buys, emergency replenishment, freight premiums, supplier substitutions, and contract commitments created by Contoso Logistics associates or approved automation.  
**Last reviewed:** 2026-01-18

## Purpose

This policy defines when procurement activity may be auto-approved, when a human-in-the-loop (HITL) approval is required, and which role must approve. It supports speed during supply chain disruption while maintaining financial control, food safety review, segregation of duties, and customer accountability. The thresholds apply to the total expected commitment value, including product cost, freight, accessorial charges, duties, rush fees, and applicable taxes.

## Standard approval thresholds

Purchases up to **$10,000** may be approved by an authorized buyer if they use an approved supplier, contracted pricing, normal lead time, and no policy exception. Purchases from **$10,001 to $50,000** require Procurement Manager approval. Purchases from **$50,001 to $250,000** require Director approval and Finance notification. Purchases above **$250,000** require VP-level approval and Finance business partner sign-off before commitment.

For automated replenishment agents, the default HITL trigger is **$50,000 total plan value**. Plans at or below that value may auto-approve only when all lines use qualified suppliers, contracted items, standard freight, and no substitute product. Plans above that value must create an approval record before any purchase order is transmitted.

## Emergency and exception rules

Human approval is required regardless of value when any line involves an unqualified supplier, substitute ingredient, alternate packaging, premium freight above 15% of product cost, customer allocation, food safety hold, supplier quality complaint, temperature excursion, expired contract, new lane, non-standard payment terms, or inventory transfer that could create shortage in another market.

Emergency buys needed to prevent restaurant outage may proceed with verbal approval from the accountable Director if the system is unavailable. The buyer must document the approval, reason, affected customer, supplier, expected cost, and recovery plan within one business day.

## HITL workflow requirements

The HITL request must show plan ID, requester or triggering automation, customer/market, SKUs, quantities, supplier, destination, total cost, freight premium, proposed delivery date, policy reason, and recommended decision. Approvers must be able to approve, reject, or request changes. An approval cannot be self-approved by the same person who created the supplier or negotiated the non-standard price.

When an AI agent creates a procurement plan, it must state why approval is or is not required. If the plan crosses a threshold, the agent must stop before order placement and create a pending approval. The UI should surface the plan to the approver with enough detail to challenge assumptions.

## Approval roles

A Procurement Manager can approve standard qualified-supplier purchases through $50,000. A Procurement Director can approve through $250,000, premium freight, and customer shortage recovery actions. VP Procurement approves commitments above $250,000, use of unqualified suppliers, or strategic supply allocation decisions. Food Safety approval is mandatory for product substitution, temperature abuse release, allergen risk, contamination concern, or recall-related purchases. Legal approval is mandatory for new terms, indemnity changes, data-sharing commitments, or supplier disputes.

## Documentation and audit

All approvals must be retained in the procurement system with timestamp, approver, decision, notes, and immutable plan details. Attachments should include supplier quote, contracted price reference, shortage analysis, freight estimate, and customer escalation where applicable. Finance audits a sample of approved and auto-approved plans monthly. Repeated threshold-splitting, missing support, or after-the-fact approvals are governance violations.

## Changes to thresholds

Threshold changes require Procurement Governance and Finance approval. Temporary threshold changes for crisis response must include scope, expiry date, monitoring owner, and post-event review. Automation thresholds must be updated in both policy documentation and application configuration before use.