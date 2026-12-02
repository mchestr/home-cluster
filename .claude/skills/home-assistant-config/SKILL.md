---
name: home-assistant-config
description: Change the live Home Assistant configuration (automations, helpers, dashboards) in the home-assistant pod with kubectl exec, then check and apply it. Use it when the owner asks you to change, add or fix a Home Assistant automation, script, helper or dashboard.
---

The Home Assistant configuration is not in this repository. It is on the PVC of the `home-assistant` Deployment in the `default` namespace, at `/config` in the `app` container. You edit it in the pod. You do not open a pull request for it.

`HASS_TOKEN` is the token of a non-admin Home Assistant user. With it, you can read states (`GET /api/states`) and call services such as `input_number.set_value`. You cannot create helpers, reload YAML, use `/api/template`, or save a dashboard. The API returns `401` or `Unauthorized` for these. For this reason, this skill edits the files and restarts Home Assistant to apply them.

The API is at `http://home-assistant.default.svc.cluster.local:8123/api`. Send the header `Authorization: Bearer $HASS_TOKEN`.

| File | Contents |
|---|---|
| `/config/automations.yaml` | Automations, with an `alias` and an `id` each |
| `/config/scripts.yaml` | Scripts |
| `/config/configuration.yaml` | YAML helpers (`input_number:`) and integrations |
| `/config/input_booleans/` | YAML `input_boolean` helpers |
| `/config/.storage/lovelace.<dashboard id>` | Dashboards in storage mode (JSON) |
| `/config/.storage/core.restore_state` | Last state of each entity, such as `input_datetime` times |

## Find what to change

1. Run `kubectl -n default get pod -l app.kubernetes.io/name=home-assistant` to get the pod name.
2. Run `grep -n '^  alias' /config/automations.yaml` in the pod to list the automations.
3. Search for the entities, the times and the words that the owner uses. Read each match with `sed -n '<start>,<end>p'`.
4. If a time in the request depends on a helper, read the state of the helper. For example, `input_datetime.jena_alarm` at 07:25 plus a 25-minute timeout gives 07:50.
5. If more than one automation agrees with the request, ask the owner which one. Tell them the alias and what it does.

Make sure that you change the automation that the owner means. An automation that only has the same time is not always the correct one.

## Edit a file

WARNING: Make a backup of each file before you edit it. The pod has no other history of these files.

6. Run `cp <file> <file>.bak-<tag>` in the pod. Use a tag that tells what the change is.
7. Edit the file with Python. Replace an exact string, and assert that it occurs one time:

   ```sh
   kubectl -n default exec <pod> -c app -- python3 -c "
   p='/config/automations.yaml'; s=open(p).read()
   old='''    timeout:\n      minutes: 25\n'''
   assert s.count(old) == 1
   open(p, 'w').write(s.replace(old, '''    timeout:\n      minutes: 35\n'''))"
   ```

   Do not use line numbers with `sed`. A wrong line number changes nothing, or it changes the wrong line.
8. Update the `description` of the automation so that it agrees with the new values.
9. Run `diff <file>.bak-<tag> <file>; true` and read the diff. `diff` exits with 1 when the files are different.
10. Run `python3 -m homeassistant --script check_config -c /config` from `/tmp`. If it shows an error, restore the backup and stop.

## Add a helper

You cannot create a UI helper with the non-admin token. Define the helper in YAML in `/config/configuration.yaml`, under `input_number:` or the matching domain. The UI cannot edit a YAML helper. Tell the owner this.

11. Do not set `initial`. With `initial`, the helper goes back to that value at each restart.
12. In a template that reads the helper, give a default, for example `{{ states('input_number.x') | int(35) * 60 }}`. Then the automation still works before the helper exists.
13. After the restart, set the value of the new helper with a service call. A new YAML `input_number` starts at its `min`:

    ```sh
    curl -X POST -H "Authorization: Bearer $HASS_TOKEN" -H "Content-Type: application/json" \
      -d '{"entity_id":"input_number.x","value":35}' \
      http://home-assistant.default.svc.cluster.local:8123/api/services/input_number/set_value
    ```

## Change a dashboard

WARNING: Home Assistant does not support direct edits of `.storage/` files. Do this only when the token cannot save the dashboard. Do it immediately before the restart, because a save in the UI before the restart overwrites your edit.

14. Make a backup of `/config/.storage/lovelace.<dashboard id>`. The main dashboard is `lovelace.lovelace`.
15. Load the JSON with Python, find the view by `path`, and assert that the cards are what you expect.
16. Add or change the card, then write the JSON.

## Apply the change

You must restart Home Assistant to load a YAML helper or an edited dashboard. If you changed only `automations.yaml`, the owner can reload automations instead: Developer Tools, YAML, Reload, Automations.

WARNING: A restart stops all automations for about a minute. Tell the owner before you restart, unless they told you to do it.

17. Run `kubectl -n default delete pod <pod>`.
18. Wait until `GET /api/states/<entity>` for the new or changed entity returns `200`.
19. Expect up to 2 container restarts with `Another Home Assistant instance is already running!`. The old pod holds the lock on `/config` until it stops. If the pod does not become ready, read `kubectl logs --previous`.
20. Run `kubectl -n default logs <new pod> -c app | grep -i -E 'error|invalid config|<entity>'`.
21. Make sure that the automation is `on`, the helper has its value, and the dashboard shows the card.

## Report

22. Tell the owner what changed, with the times that the change gives.
23. Give the path of each backup.
24. Tell the owner if they must reload automations.
