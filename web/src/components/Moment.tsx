import { moment, utcMoment } from "../format";

/** A point in time in the reader's own time zone; hovering shows it in UTC, as the agent stores it. */
export const Moment = ({ at }: { at: string | null | undefined }) =>
  at ? <time dateTime={at} title={utcMoment(at)}>{moment(at)}</time> : null;
