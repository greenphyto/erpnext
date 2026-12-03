# Customer Complaints flow on SmartFM

coretan gambar
```yaml
workflow_name: "Complaint Workflow"
date: "1/12/26"
steps:
  - step: 1
    process: "CS Receive & Review Complaint"
    details: "Customer Service menerima keluhan dan meninjau sifat/kategori masalah."
  
  - step: 2
    process: "Review Nature of Complaint & Routing"
    categories:
      - id: 1
        type: "Quality"
        route_to: "Farm (Sui Serv.)"
      - id: 2
        type: "Delivery"
        route_to: "Logistics (B. Ben)"
      - id: 3
        type: "Service"
        route_to: "Sales (Pei San)"

  - step: 3
    process: "Investigation & Status Update"
    actions:
      - "Update investigate outcome, root cause, & solution"
      - "Set status = In Progress"

  - step: 4
    process: "Implementation"
    actions:
      - "Implement solutions"
      - "Update system w/ evidence of resolution"

  - step: 5
    process: "Closure"
    actions:
      - "Update status as complete"
[cite: 1]
```

1. **Map your process into these workflow stages**

**Pending Verification is my suggested addition** to your drawing: it gives CS a chance to check the resolution before closing the case\. ERPNext Workflow supports defined states, role\-based actions and transition conditions\. 

2. **Route complaints by category**

Reading your handwritten routing as follows:

Create three **Assignment Rules** against the Issue document\. For example, the Quality rule can use:

```Python
issue_type == "Quality" and workflow_state == "In Progress"
```

Set the assigned user to the relevant ERPNext account\. Repeat for Delivery and Service\. Assignment Rules create the user’s assigned task; the Workflow controls which actions they can take\. Configure reassignment when the category changes, so the previous person does not retain an obsolete task\. 

3. **Extend the Issue form**

Use **Customize Form → Issue** to add the missing information:

Reuse the existing **Issue Type** for Quality / Delivery / Service and **Resolution Details** for the final resolution\.

For Greenphyto, linking the **Delivery Note and batch/FOMS lot** would make it easier to trace a quality complaint back to the affected production\.

4. **Configure the Workflow in ERPNext**

Search for **Workflow → New**, then configure:

- **Name:** Customer Complaint Workflow

- **Document Type:** Issue

- **Workflow State Field:** `workflow_state`

- **States and transitions:** Use the table above\.

- **Roles:** Complaint CS, Complaint Handler and Complaint Reviewer, with the appropriate Issue permissions\.

- **Doc Status:** Keep every stage at **0** because Issue is a non\-submittable document\. “Completed” is a business workflow state, not document submission\.

Keep the standard Issue status separate from the detailed workflow:

The repository’s standard Issue statuses are `Open`, `Replied`, `On Hold`, `Resolved` and `Closed`\. Use the Workflow’s **Update Field / Update Value** settings to map these where appropriate\.

5. **Enforce completion requirements**

Configure the following checks:

- Before routing: category and responsible person must be filled\.

- Before implementation: investigation, root cause and proposed action must be recorded\.

- Before verification: action taken and resolution evidence must be present\.

- Before completion: verification remarks must be recorded, and only the authorised reviewer can close the complaint\.



