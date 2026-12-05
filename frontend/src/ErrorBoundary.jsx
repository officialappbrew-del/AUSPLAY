import { Component } from "react";

export default class ErrorBoundary extends Component {
  state = { error: null };

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    console.error("A rendering error interrupted the application.", error, info);
  }

  render() {
    if (!this.state.error) return this.props.children;

    return (
      <section
        className={this.props.onExit ? "game-section game-error-fallback" : "app-error-fallback"}
        role="alert"
      >
        <h2>{this.props.onExit ? "The game could not be displayed" : "AusPlay ran into a problem"}</h2>
        <p>{this.props.onExit
          ? "Something went wrong while drawing this screen. Your game may still be saved. You can reload the page or return to the games list."
          : "Something went wrong while drawing this screen. Reload the page to try again."}
        </p>
        <div className="game-error-actions">
          {this.props.onExit && (
            <button className="btn-secondary" type="button" onClick={this.props.onExit}>
              Return to games
            </button>
          )}
          <button className="btn" type="button" onClick={() => window.location.reload()}>
            Reload page
          </button>
        </div>
      </section>
    );
  }
}
