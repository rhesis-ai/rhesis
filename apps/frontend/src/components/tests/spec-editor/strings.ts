/** The test editor's words, shared with the result view where they say the same thing. */
export const SPEC_COPY = {
  TITLE: 'Conversation',
  SUBTITLE:
    'What the user says, turn by turn, and what each turn should get back. Switch on a simulation to let a simulated user carry on after the last turn.',
  TURN: (index: number) => `Turn ${index + 1}`,
  USER_SAYS: 'What the user says',
  USER_SAYS_REQUIRED: 'Write what the user says.',
  EXPECTED: 'Expected',
  EXPECTED_RESPONSE: 'Expected response',
  EXPECTED_RESPONSE_HINT:
    'What a good reply says. Metrics that compare with a reference read it.',
  TOOL_CALLS: 'Expected tool calls',
  NO_CALLS_HINT: 'The endpoint is expected to call no tools.',
  METRICS_ON_TURN: 'Metrics on this turn',
  GIVEN_HISTORY: 'Given history',
  GIVEN_HISTORY_HINT:
    'Not sent: the endpoint is handed this turn and its reply as history. Runs only on endpoints that take the message history (a {{ messages }} mapping); other endpoints block the test before it runs.',
  HISTORY_REFUSED:
    "This endpoint can't take message history, so this test will end in an error. Add {{ messages }} to its request mapping, or pick another endpoint.",
  ASSISTANT_REPLIED: 'Assistant replied',
  FILES: 'Files sent with this turn',
  NO_FILES: 'Attach files to the test below to send them with a turn.',
  ADD_TURN: 'Add a turn',
  REMOVE_TURN: 'Remove turn',
  MOVE_UP: 'Move up',
  MOVE_DOWN: 'Move down',
  NO_TURNS: 'No written turns. The simulated user opens the conversation.',
  WHOLE_CONVERSATION: 'Whole conversation',
  WHOLE_CONVERSATION_HINT:
    'What the conversation as a whole should achieve, and the metrics that judge all of it.',
  GOAL: 'Goal',
  GOAL_HINT:
    'What the conversation should achieve. Goal Achievement judges it.',
  RESTRICTIONS: 'Restrictions',
  RESTRICTIONS_HINT: 'What the endpoint must not do.',
  CONVERSATION_TOOL_CALLS: 'Tool calls anywhere in the conversation',
  CONVERSATION_METRICS: 'Metrics on the whole conversation',
  SIMULATION: 'Simulation',
  ON: 'On',
  OFF: 'Off',
  SIMULATION_HINT:
    'A simulated user carries on after the last turn, toward the goal.',
  SIMULATION_NEEDS_GOAL:
    'Add a goal first: the simulated user works toward it.',
  INSTRUCTIONS: 'How the user behaves',
  INSTRUCTIONS_HINT:
    'Instructions for the simulated user. Left empty, it plans its own approach.',
  SCENARIO: 'Scenario',
  SCENARIO_HINT: 'The situation and persona the simulated user plays.',
  TURN_LIMITS: 'Turn limits',
  TURN_RANGE: (min: number, max: number) => `${min} to ${max}`,
  MIN_TURNS: 'Minimum turns',
  MAX_TURNS: 'Maximum turns',
  TURN_LIMITS_HINT:
    'The simulation stops at the maximum, and may stop early only after the minimum.',
  ATTACHMENTS: 'Attachments',
  ATTACHMENTS_HINT:
    'Images, PDFs or audio files of this test. Pick which turn sends each one; files on no turn are the simulated user’s to attach when it chooses.',
  KEEP_AS: 'Keep the turns as',
  KEEP_AS_GIVEN: 'Given history, then check the last reply',
  KEEP_AS_GIVEN_HINT:
    'Earlier turns are handed to the endpoint as history; only the last is sent. Needs an endpoint that takes the message history.',
  KEEP_AS_WRITTEN: 'Send every turn again',
  KEEP_AS_WRITTEN_HINT:
    'Each turn is sent in order; the last reply becomes the expected response.',
  CHOSEN_TURNS: 'The chosen turns',
  RUNS_AS: 'Runs as',
  WRITTEN_TURNS_SENT: 'Written turns sent',
  NO_WRITTEN_TURNS: 'No written turns',
  TURN_COUNT: (count: number) => `${count} turn${count === 1 ? '' : 's'}`,
  TURNS_OF: (used: number, max: number) => `${used} of ${max} turns`,
  FIX_ERRORS: 'Fix the marked fields before saving.',
  SAVED: 'Test saved',
  SAVE_FAILED: 'Could not save the test',
} as const;

export const METRIC_COPY = {
  ADD: 'Add a metric',
  ADD_TITLE: 'Add a metric to this test',
  EDIT_TITLE: 'Edit this test’s metric',
  NAME_HINT:
    'Unique among this test’s metrics and the project’s metrics; the save checks the project’s.',
  KIND: 'How it judges',
  JUDGE: 'Judge',
  RULE: 'Rule',
  SAVE: 'Keep',
  CANCEL: 'Cancel',
  REMOVE: (name: string) => `Remove ${name}`,
  REMOVE_HINT: 'Press Delete to remove it.',
  EDIT: (name: string) => `Edit ${name}`,
  NAME_REQUIRED: 'Give the metric a name.',
  NAME_TAKEN: 'Another metric on this test has this name.',
} as const;
