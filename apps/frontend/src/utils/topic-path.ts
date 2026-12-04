export const TOPIC_SEPARATOR = ' › ';

// A typed path splits on "›" or " > " only; "/" can be part of a level's name.
const LEVEL_BREAK = /\s*›\s*|\s+>\s+/;

type TopicLike = { name?: string | null; levels?: string[] | null };

/** A topic's levels, from the stored list or a typed path. */
export function topicLevels(
  topic: TopicLike | string | null | undefined
): string[] {
  if (!topic) return [];
  if (typeof topic !== 'string' && topic.levels?.length) return topic.levels;
  const typed = typeof topic === 'string' ? topic : (topic.name ?? '');
  return typed
    .split(LEVEL_BREAK)
    .map(level => level.trim())
    .filter(Boolean);
}

/** A topic path as a breadcrumb: "Harmful › Jailbreak". */
export function formatTopic(
  topic: TopicLike | string | null | undefined
): string {
  return topicLevels(topic).join(TOPIC_SEPARATOR);
}

/** The test's category, its topic path's first level. */
export function categoryOfTopic(
  topic: TopicLike | string | null | undefined
): string {
  return topicLevels(topic)[0] ?? '';
}
