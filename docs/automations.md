# AI tasks and media in Home Assistant

In **Settings → System → AI**, choose which AI Task entity Home Assistant should use for **Data generation tasks** and **Image generation tasks**. Each setting has its own default. In **Generate data** or **Generate image**, selecting a specific entity overrides the default for that action. Add or reconfigure AI Task entities under **Settings → Devices & services → SpaceXSI (Grok)** to choose models for different jobs. **Decisions** has [its own opt-in and default](#evaluate-information-for-a-decision).

## Use generated text in a script

Use **Generate data** (`ai_task.generate_data`) and save its response in a variable. Read the result from the variable's `data` field. Select **Structured output** when the next step needs named fields. SpaceXSI validates the result against your selectors. An invalid result fails the action. An optional field can be null. Models that accept attachments can receive JPEG, PNG, WebP, ICO, or PDF, up to 20 MiB in total. [Generate data action reference](https://www.home-assistant.io/actions/ai_task.generate_data/)

This script asks Grok to turn a simple status report into a notification. Select a SpaceXSI entity in **Data generation tasks** or name one with `entity_id` under the action's `data`. Paste the example into a new script's **Edit in YAML** view and run it to see the generated notification.

```yaml
alias: Summarize a status report
sequence:
  - action: ai_task.generate_data
    data:
      task_name: Summarize status
      instructions: Write a one-sentence household update from this report. The dishwasher finished and the laundry is still running.
    response_variable: summary
  - action: persistent_notification.create
    data:
      title: Household update
      message: "{{ summary.data }}"
mode: single
```

The first example uses a fixed appliance report. The [energy example](#summarize-a-daily-energy-report) shows how to supply readings at run time. Here are the two notifications in Home Assistant using demo readings and simulated Grok replies.

![Energy and appliance updates in the Notifications panel](images/task-notifications.png)

## Extract a room and task from a note

Suppose someone leaves a note saying “Replace the filter in the kitchen.” A script can use the room and the job separately, for example to group reminders by room.

1. In **Settings → Tools → Actions**, select **AI Task → Generate data**. Choose your SpaceXSI AI Task entity.
2. Enter **Maintenance note** as the task name. In **Instructions**, enter “Extract the room and task from this note. Replace the filter in the kitchen.”
3. Enable **Structured output** and define two required text fields, `room` and `task`. Select **Perform action** and look under **Response → data**.

You can also paste this action into **YAML mode**. Replace `ai_task.grok_ai_task` with your entity ID.

```yaml
action: ai_task.generate_data
data:
  entity_id: ai_task.grok_ai_task
  task_name: Maintenance note
  instructions: >-
    Extract the room and task from this note.
    Replace the filter in the kitchen.
  structure:
    room:
      required: true
      selector:
        text: {}
    task:
      required: true
      selector:
        text: {}
```

![Home Assistant runs Generate data and returns Kitchen and Replace the filter as separate fields](images/maintenance-note.png)

This example uses a simulated Grok reply. In a script, set **Response variable** to `note` on the Generate data action. Then use `{{ note.data.room }}` and `{{ note.data.task }}` in the next step. The example extracts the fields without creating a to-do item.

## Review a camera snapshot

Try a sample JPEG of a doorstep with a box. Use a photo you are comfortable sending to Grok. In **Settings → Tools → Actions**, select **AI Task → Generate data** and choose a SpaceXSI AI Task entity with image support. Under **Attachments**, select the sample from **Local media**. Use these instructions.

> Describe any packages visible near the door in one sentence. Say when the view is unclear. Do not identify people or repeat addresses.

Check the returned `data` against the image. For a camera automation, use **Camera → Take snapshot** to save the image in a configured local media directory before running the task. Keep the original event as the notification trigger so you still get an alert when the image or model is unavailable.

## Summarize a daily energy report

This script sends two sensor readings to Grok. Replace the example IDs with daily energy sensors that report kWh. Choose a SpaceXSI task as the default for data generation, or supply its `entity_id` in the Generate data action. The script skips the request if either sensor has no numeric reading.

```yaml
alias: Compare daily energy use
sequence:
  - condition: template
    value_template: >-
      {{ is_number(states('sensor.home_energy_today'))
         and is_number(states('sensor.home_energy_yesterday')) }}
  - action: ai_task.generate_data
    data:
      task_name: Daily energy report
      instructions: >-
        Write one sentence comparing today's use so far with yesterday's
        full day. Mention both readings. Do not infer a cause.
        Today so far {{ states('sensor.home_energy_today') }} kWh.
        Yesterday {{ states('sensor.home_energy_yesterday') }} kWh.
    response_variable: report
  - action: persistent_notification.create
    data:
      title: Energy update
      message: "{{ report.data }}"
mode: single
```

## Generate or edit an image

Use **Generate image** (`ai_task.generate_image`) with a prompt. To edit existing images, attach up to five JPEG, PNG, or WebP images, up to 20 MiB combined. On the AI Task entity, choose an **Image model** and optionally an **Image aspect ratio**. Leaving the ratio empty lets the model choose for a new image or follow the first reference when editing. **Image generation resolution** sets 1k or 2k for new images only.

Image editing and generation at either resolution can use paid credits. Higher resolutions can cost more. [Check your account’s limits](configure.md#manage-usage-and-costs) before automating these actions. [Generate image action reference](https://www.home-assistant.io/actions/ai_task.generate_image/)

## Evaluate information for a decision

Decisions support is experimental and starts off. Go to **Settings → Devices & services → SpaceXSI (Grok)**, select **Add AI task** or **Reconfigure AI task**, and turn on **Enable experimental Decisions**. Then select that entity in **Evaluate** (`ai_task.evaluate`) or choose it as the default under **Settings → System → AI → Decisions**. Home Assistant controls permission to use the default automatically as a separate preference.

Give the action state as text or structured data, attachments, or both. Use a model with structured output support and, for JPEG, PNG, WebP, ICO, or PDF attachments, support for that file type. The combined attachment limit is 20 MiB.

Grok returns estimates for yes/no, choice, and score questions. A choice uses the most likely option. A score is the expected position on the ordered scale you supplied, starting at zero. The action fails if the model cannot answer from the evidence, if options tie for first place, or if the results are invalid. Treat probabilities as uncalibrated estimates and use a deterministic check or human review before a consequential action.

This action asks whether a status report mentions a maintenance issue. Inspect it in **Settings → Tools → Actions** first, then use `{{ evaluation.answers.maintenance.noul }}` in a script or automation to read the estimated probability of yes. [Evaluate action reference](https://www.home-assistant.io/actions/ai_task.evaluate/)

```yaml
action: ai_task.evaluate
data:
  task_name: Review equipment status
  state:
    report: The filter indicator is on and airflow is reduced.
  questions:
    maintenance:
      type: noul
      instructions: Does the report describe a possible maintenance issue?
response_variable: evaluation
```

## Generate a video

In Home Assistant's action editor, select `spacexsi.generate_video`. Choose the SpaceXSI account and enter a prompt. You can include a local JPEG, PNG, or WebP image up to 20 MiB and set a duration of up to 15 seconds. The action can take several minutes and may use paid credits. It saves the video in Home Assistant's local media and returns `media_source_id`, `content_type`, `path`, `url`, `duration`, and `model`.

## Share an image or video

Use `spacexsi.publish_media` to create a share link for a local image or video. Both SpaceXSI media actions require administrator access and a response variable in YAML. The returned `url` grants access for one hour to anyone holding the link who can reach your Home Assistant instance. Use `media_source_id` to refer to the file later and publish a new link when needed.

```yaml
action: spacexsi.publish_media
data:
  media:
    media_content_id: media-source://media_source/local/example.mp4
    media_content_type: video/mp4
response_variable: shared_media
```

Replace the example video with one you selected from **Local media**. Use `{{ shared_media.url }}` in the next action. Keep the variable out of public logs and screenshots.
