/** The test page's words, shared with the result views where they say the same thing. */
export const SPEC_COPY = {
  TITLE: 'Test configuration',
  /** A turn by place, as users count them: what the user says, and its reply. */
  TURN: (place: number) => `Turn ${place + 1}`,
  ON_TURN: (place: number) => `on turn ${place + 1}`,
  TURN_COUNT: (count: number) => `${count} turn${count === 1 ? '' : 's'}`,
  TURNS_OF: (used: number, max: number) => `${used} of ${max} turns`,

  // Conversation tab
  CONVERSATION: 'Conversation',
  CONVERSATION_HINT:
    'What the user says, turn by turn. Sent the same way every run.',
  USER_SAYS: 'What the user says',
  USER_SAYS_REQUIRED: 'Write what the user says.',
  EXPECTED_RESPONSE_HINT: 'Optional. What a good reply says. Never sent.',
  NO_EXPECTED_RESPONSE: 'None written.',
  WHO_REPLIES: 'Reply',
  ENDPOINT_REPLIES: 'Your endpoint answers',
  YOU_REPLY: 'You write it',
  WRITTEN_REPLY: 'Reply',
  HISTORY: 'Earlier conversation, not sent',
  HISTORY_HINT:
    'Not sent on its own. Your endpoint gets this turn as earlier conversation.',
  HISTORY_REFUSED:
    "This endpoint can't take earlier conversation, so this test will end in an error. Add {{ messages }} to its request mapping, or pick another endpoint.",
  LAST_IS_HISTORY:
    'You write the reply of the last turn, so nothing would be sent. Let your endpoint answer it, or add a turn after it.',
  NO_TURNS: 'No scripted turns. Penelope opens the conversation.',
  THEN_PENELOPE: 'Then Penelope carries on as the user. See Simulation.',
  ADD_TURN: 'Add turn',
  REMOVE_TURN: 'Remove turn',
  FILES: 'Files sent in this turn',
  ATTACHMENTS: 'Attachments',
  ATTACHMENTS_HINT:
    'Images, PDFs or audio files. Pick which turn sends each one.',
  ATTACHMENTS_PENELOPE: 'Penelope can attach the rest when she chooses.',

  // Simulation tab
  SIMULATION: 'Simulation',
  NO_SIMULATION: 'No simulation',
  NO_SIMULATION_HINT:
    'This is a scripted test. Set up a simulation and Penelope, the Rhesis testing agent, carries on after the last turn, toward a goal.',
  SET_UP_SIMULATION: 'Set up simulation',
  REMOVE_SIMULATION: 'Remove simulation',
  PENELOPE_NOTE:
    'Penelope, the Rhesis testing agent, runs the simulation. After the last scripted turn she plays the user, works toward the goal and keeps to the restrictions. Her messages change from run to run.',
  GOAL: 'Goal',
  GOAL_HINT:
    'What Penelope works toward. Goal Achievement judges whether the conversation got there.',
  SIMULATION_NEEDS_GOAL: 'Write a goal: Penelope works toward it.',
  SCENARIO: 'Situation',
  SCENARIO_HINT: 'What happened before this conversation.',
  INSTRUCTIONS: 'How Penelope plays the user',
  INSTRUCTIONS_HINT:
    'How the user behaves. Left empty, Penelope plans her own approach.',
  RESTRICTIONS: 'Restrictions',
  RESTRICTIONS_HINT:
    'What your endpoint must not do. Penelope probes them, and they are judged.',
  MORE_OPTIONS: 'More options: turn limits',
  FEWER_OPTIONS: 'Fewer options',
  TURN_LIMITS: 'Turn limits',
  TURN_RANGE: (min: number, max: number) => `${min} to ${max}`,
  TURN_LIMITS_SUMMARY: (min: number, max: number) =>
    `Stops after at most ${max} turns; may stop early after ${min}.`,
  MIN_TURNS: 'Minimum turns',
  MAX_TURNS: 'Maximum turns',
  TURN_LIMITS_HINT:
    'Turns Penelope takes. She stops at the maximum, and may stop early only after the minimum.',

  // Evaluation tab
  EVALUATION: 'Evaluation',
  EVALUATION_HINT:
    'The metrics that judge this test, and what they compare with.',
  FROM_TEST_SET: (name: string) => `from the test set ${name}`,
  FROM_REQUIREMENT: 'from the requirement',
  FROM_PROJECT: 'from the project’s defaults',
  ADDED_ON_TEST: 'added on this test',
  WRITTEN_FOR_TEST: 'written for this test',
  NO_METRICS:
    'No metrics judge this test yet. Add one, or give its test set or requirement metrics.',
  INHERITED_HINT:
    'Metrics from the project, a test set or a requirement apply to every test there; change them where they are set.',
  ADD_METRIC: 'Add metric',
  REMOVE_METRIC: (name: string) => `Remove ${name}`,
  COMPARES_RESPONSE: (name: string) =>
    `${name} compares each reply with its expected response.`,
  READS_GOAL: (name: string) =>
    `${name} reads the goal and restrictions in Simulation.`,
  NEEDS_SIMULATION: (name: string) =>
    `${name} judges the simulation goal, and this test has no simulation.`,
  EXPECTED_RESPONSE: 'Expected response',
  A_RESPONSE: 'expected response',
  A_CONTEXT: 'expected context',
  SOME_CALLS: 'expected tool calls',
  SOME_RESTRICTIONS: 'restrictions',
  TEST_LACKS: (what: string) =>
    `This test has no ${what}, so this metric can’t judge it.`,
  TURNS_LACK: (what: string, places: number[]) => {
    const names = places.map(place => String(place + 1));
    const last = names.pop();
    return names.length
      ? `Turns ${names.join(', ')} and ${last} have no ${what} to compare with.`
      : `Turn ${last} has no ${what} to compare with.`;
  },
  PINNED_TO_HISTORY: (place: number) =>
    `The reply of turn ${place + 1} is written in the test, so this metric has nothing to judge.`,
  NOTHING_EXPECTED:
    'This test has nothing to compare with yet, so this metric can’t judge it.',
  WRITE_RESPONSE: 'Write an expected response',
  TOOL_CALLS: 'Tool calls for the whole test',
  TOOL_CALLS_HINT:
    'The tools your endpoint should call anywhere in the test, in order. Tool call metrics compare with them.',
  TURN_TOOL_CALLS: (place: number) => `Tool calls in turn ${place + 1}`,
  CONTEXT: 'Expected context',
  CONTEXT_HINT:
    'Text the search should find, such as “Refunds are possible within 30 days”.',
  CONTEXT_ITEM: (place: number, index: number) =>
    `Expected context ${index + 1} in turn ${place + 1}`,
  CONTEXT_FOR: (place: number, says: string) => `Turn ${place + 1}: “${says}”`,
  ADD_CONTEXT: 'Add context',
  REMOVE_CONTEXT: (place: number, index: number) =>
    `Remove expected context ${index + 1} in turn ${place + 1}`,
  NO_CONTEXT: 'None expected.',
  NO_CALLS_HINT: 'The endpoint is expected to call no tools.',
  NO_TOOL_CALLS: 'None expected.',
  INTERPRETATION: 'How the goal and restrictions are read',
  HIDE_INTERPRETATION: 'Hide how the goal and restrictions are read',
  LOAD_EVALUATION_FAILED: 'Could not load the metrics that judge this test',

  // Parameters tab
  PARAMETERS: 'Parameters',
  PARAMETERS_HINT:
    'Per-test values your endpoint mapping can read as {{ test_parameters.<key> }}.',
  NO_PARAMETERS: 'No parameters.',
  PARAMETERS_INVALID: 'Parameters must be a JSON object.',

  FIX_ERRORS: 'Fix the marked fields before saving.',
  SAVED: 'Test saved',
  SAVE_FAILED: 'Could not save the test',
} as const;

export const METRIC_COPY = {
  ADD_TITLE: 'Write a metric for this test',
  EDIT_TITLE: 'Edit this test’s metric',
  NAME_HINT:
    'Unique among this test’s metrics and the project’s metrics; the save checks the project’s.',
  KIND: 'How it judges',
  JUDGE: 'Judge',
  RULE: 'Rule',
  SAVE: 'Keep',
  CANCEL: 'Cancel',
  EDIT: (name: string) => `Edit ${name}`,
  NAME_REQUIRED: 'Give the metric a name.',
  NAME_TAKEN: 'Another metric on this test has this name.',
  WRITE_FOR_TEST: 'Write a metric for this test only',
} as const;
