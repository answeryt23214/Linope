import { useEffect, useState } from "react";

interface Question {
  id: string;
  prompt: string;
}

export function Questions() {
  const [items, setItems] = useState<Question[]>([]);
  const [answer, setAnswer] = useState("");
  useEffect(() => {
    const kernel = window.linopeDesktop?.kernel;
    if (!kernel) return;
    return kernel.subscribe((event) => {
      if (event.kind === "kernel.snapshot") {
        setItems(
          ((event.data.questions ?? []) as any[]).map((q) => ({
            id: q.id,
            prompt: JSON.stringify(q.prompt.questions ?? q.prompt),
          })),
        );
        return;
      }
      if (event.kind === "question.answered") {
        setItems((rest) => rest.filter((q) => q.id !== event.data.id));
        return;
      }
      if (event.kind !== "question") return;
      const id = String(event.data.id || "");
      if (!id) return;
      setItems((current) =>
        current.some((item) => item.id === id)
          ? current
          : [
              ...current,
              {
                id,
                prompt: JSON.stringify(
                  (event.data.prompt as any)?.questions ??
                    event.data.prompt ??
                    "需要回答",
                ),
              },
            ],
      );
    });
  }, []);
  if (!items.length) return null;
  const current = items[0];
  return (
    <form
      className="pointer-events-auto flex gap-2 px-3 pb-2"
      onSubmit={(event) => {
        event.preventDefault();
        const kernel = window.linopeDesktop?.kernel;
        if (!kernel || !current) return;
        void kernel
          .call("kernel.answer", {
            id: current.id,
            value: { answers: [answer] },
          })
          .then(() => {
            setItems((rest) => rest.filter((q) => q.id !== current.id));
            setAnswer("");
          })
          .catch((error) => setAnswer(String(error)));
      }}
    >
      <label className="min-w-0 flex-1 text-[13px] text-[#1c1c1e]">
        {current.prompt}
        <input
          className="mt-1 w-full border-0 bg-white/80 px-2 py-1"
          value={answer}
          onChange={(event) => setAnswer(event.target.value)}
        />
      </label>
      <button className="cursor-pointer border-0 bg-transparent" type="submit">
        回答
      </button>
    </form>
  );
}
