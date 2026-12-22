import { Component } from "react";
import { AlertTriangle } from "lucide-react";
import Button from "./ui/Button";
import { Card } from "./ui/Card";

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  handleReload = () => {
    this.setState({ hasError: false });
    window.location.reload();
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen flex items-center justify-center bg-surface-canvas px-4 py-10">
          <Card className="w-full max-w-md p-6 sm:p-8 text-center space-y-4">
            <div className="w-11 h-11 mx-auto rounded-full bg-brand-aqua-soft text-brand-ocean flex items-center justify-center">
              <AlertTriangle className="w-5 h-5" aria-hidden="true" />
            </div>
            <h1 className="text-lg font-semibold text-ink">
              Something went wrong
            </h1>
            <p className="text-sm text-ink-muted">
              An unexpected error occurred while rendering this page. Reload the
              page to continue.
            </p>
            <Button variant="primary" onClick={this.handleReload}>
              Reload Page
            </Button>
          </Card>
        </div>
      );
    }

    return this.props.children;
  }
}
