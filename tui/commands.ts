// Only invocations may overlap. Management commands retain submission order.
export function isInvocation(text: string): boolean {
  return /^(?:ask\s|load\s+(?!env\b|message\b)\S+\s|model\s+run\s|service\s+load\s)/i.test(text)
}

export function commandQueue() {
  let tail = Promise.resolve()
  return (text: string, work: () => Promise<unknown>) => {
    if (isInvocation(text)) return work()
    const result = tail.then(work)
    tail = result.then(() => {}, () => {})
    return result
  }
}
