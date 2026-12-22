import React from 'react';
import { AlertTriangle, RefreshCw } from 'lucide-react';

/** Last-resort screen when a render error escapes: explain, and offer a clean reload. */
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, errorInfo) {
    console.error('ContractLens render error:', error, errorInfo);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="crash">
        <div className="crash__card glass" role="alert">
          <AlertTriangle size={28} color="var(--signal-danger)" />
          <h2>Something broke on this screen.</h2>
          <p>Your contracts are safe on the server. Reloading usually fixes it.</p>
          <pre>{String(this.state.error?.message || this.state.error)}</pre>
          <button className="btn btn--primary" onClick={() => { window.location.href = window.location.pathname; }}>
            <RefreshCw size={15} /> Reload
          </button>
        </div>
      </div>
    );
  }
}
