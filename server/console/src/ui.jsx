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

export const Icon = ({ name, flip }) => <span className={flip ? "icon flip" : "icon"} aria-hidden="true">{name}</span>;

export const PageHeader = ({ title, children, actions }) => (
  <header className="page-header">
    <div><h1>{title}</h1>{children && <p>{children}</p>}</div>
    {actions && <div className="row center">{actions}</div>}
  </header>
);

export const Badge = ({ tone = "", children }) => <span className={`badge ${tone}`}>{children}</span>;

export const ErrorBox = ({ error }) => error
  ? <div className="banner error" role="alert"><Icon name="error" />{error.message || String(error)}</div> : null;
export const Notice = ({ children }) => children
  ? <div className="banner success" role="status"><Icon name="check_circle" />{children}</div> : null;
export const Loading = ({ loading }) => loading ? <p className="muted">טוען…</p> : null;
