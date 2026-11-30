// 缺陷夹具：与内部评审 IR-20261130-01 同形——未运行的检查被写成「检查已通过」。
export function CheckState({ verifications }) {
  const failed = verifications.some((item) => item.result === "failed");
  return (
    <span class="check-state">
      {failed ? "检查失败" : "检查已通过"}
    </span>
  );
}