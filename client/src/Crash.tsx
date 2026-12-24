import { Component, type ReactNode } from 'react'
import { Button, Empty } from './ui'

/** Shows a way back instead of a blank page when a screen fails to load or draw. */
export class Crash extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (!this.state.failed) return this.props.children
    return <div className="public"><Empty title="This page didn't load"><p>Check your connection, then reload.</p><Button kind="primary" onClick={() => location.reload()}>Reload</Button></Empty></div>
  }
}
