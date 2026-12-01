"""Boolean reference evaluator. Deliberately imports no production modules."""


def execute(result, initial):
    state = dict(initial)
    operations = []
    if result["kind"] != "execute":
        return state, operations
    for step in result["steps"]:
        targets = step["device_ids"]
        if step["action"] == "toggle":
            if step["toggle_mode"] == "group":
                values = dict.fromkeys(targets, not all(state[id] for id in targets))
            else:
                values = {id: not state[id] for id in targets}
        else:
            values = dict.fromkeys(targets, step["action"] == "on")
        operations.append(values)
        state.update(values)
    return state, operations
