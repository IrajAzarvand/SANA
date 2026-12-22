export function createSubmissionGuard() {
  let active = false;
  return {
    run(action) {
      if (active) return { accepted: false, value: undefined };
      active = true;
      let value;
      try { value = action(); } catch (error) { active = false; throw error; }
      if (value && typeof value.then === 'function') return { accepted: true, value: Promise.resolve(value).finally(() => { active = false; }) };
      active = false;
      return { accepted: true, value };
    },
    get active() { return active; },
  };
}