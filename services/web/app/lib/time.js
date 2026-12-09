// Times come from the API in UTC. Show them in the clinic's own time zone, whatever the viewer's is.
export const localTime = (iso, timeZone) =>
  new Intl.DateTimeFormat([], { timeZone, hour: "2-digit", minute: "2-digit" }).format(new Date(iso));

export const localDateTime = (iso, timeZone) =>
  new Intl.DateTimeFormat([], { timeZone, dateStyle: "full", timeStyle: "short" }).format(new Date(iso));

// Today's date in a time zone, as YYYY-MM-DD.
export const todayIn = (timeZone, offsetDays = 0) =>
  new Intl.DateTimeFormat("en-CA", { timeZone }).format(new Date(Date.now() + offsetDays * 86400000));
