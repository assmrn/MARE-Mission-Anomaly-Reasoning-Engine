const { setTimeout: delay } = require("node:timers/promises");
const { performance } = require("node:perf_hooks");

const finalFailures = new Set([
  "deployment_failed",
  "deployment_content_failed",
  "deployment_cancelled",
  "deployment_lost",
]);

function retryable(error) {
  return error.status === 404 || error.status >= 500;
}

module.exports = async function deploy({
  github,
  context,
  core,
  artifactId,
  artifactName,
  wait = delay,
  now = () => performance.now(),
}) {
  if (context.eventName !== "push" || context.ref !== "refs/heads/main") {
    throw new Error("Pages deployment requires a push to main");
  }
  const id = Number(artifactId);
  if (!/^\d+$/.test(artifactId) || id <= 0 || !Number.isSafeInteger(id)) {
    throw new Error("Pages upload did not return a valid artifact ID");
  }

  const params = { ...context.repo, request: { timeout: 10000 } };
  const deadline = now() + 60000;
  let artifact;
  // The upload can finish before artifact metadata is visible. Wait for this
  // exact ID and never deploy a different artifact with a matching name.
  while (now() < deadline) {
    try {
      const response = await github.rest.actions.getArtifact({
        ...params,
        artifact_id: id,
      });
      artifact = response.data;
      break;
    } catch (error) {
      if (!retryable(error)) throw error;
      await wait(2000);
    }
  }
  if (!artifact) {
    throw new Error(`Pages artifact ${id} was not visible within 60 seconds`);
  }
  if (
    artifact.id !== id ||
    artifact.name !== artifactName ||
    artifact.expired !== false ||
    artifact.workflow_run?.id !== context.runId ||
    artifact.workflow_run?.head_sha !== context.sha
  ) {
    throw new Error(
      `Pages artifact ${id} does not match this workflow attempt and commit`,
    );
  }

  const { data: main } = await github.rest.git.getRef({
    ...params,
    ref: "heads/main",
  });
  if (main.object.sha !== context.sha) {
    throw new Error("This build is no longer the tip of main");
  }

  // Submit once. Repeating a POST after a transport error could deploy twice.
  const { data: deployment } = await github.request(
    "POST /repos/{owner}/{repo}/pages/deployments",
    {
      ...params,
      artifact_id: id,
      pages_build_version: context.sha,
      oidc_token: await core.getIDToken(),
    },
  );
  const deploymentId = deployment.id;
  if (typeof deploymentId !== "string" || !deploymentId) {
    throw new Error("GitHub Pages returned no deployment ID");
  }
  core.info(`Created Pages deployment ${deploymentId} for artifact ${id}`);

  const statusParams = { ...params, deployment_id: deploymentId };
  const end = now() + 540000;
  while (now() < end) {
    let status;
    try {
      const { data } = await github.request(
        "GET /repos/{owner}/{repo}/pages/deployments/{deployment_id}",
        statusParams,
      );
      status = data.status;
    } catch (error) {
      if (!retryable(error)) throw error;
      core.warning(
        `Pages deployment status unavailable (HTTP ${error.status})`,
      );
    }
    if (status === "succeed") {
      core.setOutput("page_url", deployment.page_url);
      core.info("GitHub Pages reported success");
      return;
    }
    if (finalFailures.has(status))
      throw new Error(`Pages deployment ${status}`);
    await wait(5000);
  }
  throw new Error(
    `Pages deployment ${deploymentId} did not finish within nine minutes. Check its status before rerunning.`,
  );
};
