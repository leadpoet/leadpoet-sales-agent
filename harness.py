

def run_icp(icp: dict) -> list[dict]:
    from tyche_arena.host import run

    return run(icp)


def run_task(task: dict, *, model: str, complete=None, world=None, max_steps=90, max_tokens=8192,
             resume=None, record=None, public_company_requests=None):
    """Dispatch a task from the trusted host. The host owns assignment and budget."""
    if not isinstance(model, str) or "/" not in model or not model.isascii():
        raise ValueError("an assigned provider model id is required")
    if task["type"] == "lead_research":
        if resume is not None or record is not None:
            raise ValueError("workflow checkpoints require a synthetic task")
        from tyche_arena.host import run
        if public_company_requests is not None:
            return run(task["icp"], assigned_model=model, public_company_requests=public_company_requests)
        return run(task["icp"], assigned_model=model)
    if public_company_requests is not None:
        raise ValueError("public company sources require a lead_research task")
    if task["type"] == "workflow":
        from sales_workflow.runner import run_workflow
        return run_workflow(task["scenario"], model, complete, world=world, max_steps=max_steps,
                            max_tokens=max_tokens, resume=resume, record=record)
    raise ValueError("unsupported task type")
