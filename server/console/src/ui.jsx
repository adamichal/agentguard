import React, { useCallback, useEffect, useState } from "react";

// load(): runs an async function now and whenever reload() is called; returns { data, error, loading, reload }
export function useLoad(fn, deps = []) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const run = useCallback(() => {
    setState((s) => ({ ...s, loading: true }));
    fn().then((data) => setState({ data, error: null, loading: false }),
              (error) => setState({ data: null, error, loading: false }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(run, [run]);
  return { ...state, reload: run };
}

export const ErrorBox = ({ error }) => error ? <div className="error">{error.message || String(error)}</div> : null;
export const Notice = ({ children }) => children ? <div className="notice">{children}</div> : null;
export const Loading = ({ loading }) => loading ? <p className="muted">טוען…</p> : null;
