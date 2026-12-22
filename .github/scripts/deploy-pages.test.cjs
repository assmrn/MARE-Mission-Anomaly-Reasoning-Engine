const assert = require("node:assert/strict");
const { test } = require("node:test");
const deploy = require("./deploy-pages.cjs");

function fixture() {
  const context = {
    eventName: "push",
    ref: "refs/heads/main",
    repo: { owner: "test", repo: "site" },
    runId: 111,
    sha: "a".repeat(40),
  };
  const artifact = {
    id: 42,
    name: "github-pages-111-2",
    expired: false,
    workflow_run: { id: context.runId, head_sha: context.sha },
  };
  const calls = [];
  const outputs = [];
  let elapsed = 0;
  return {
    artifact,
    calls,
    outputs,
    options: {
      context,
      artifactId: "42",
      artifactName: "github-pages-111-2",
      core: {
        getIDToken: async () => "test-oidc",
        info() {},
        warning() {},
        setOutput: (...args) => outputs.push(args),
      },
      github: {
        rest: {
          actions: { getArtifact: async () => ({ data: artifact }) },
          git: {
            getRef: async () => ({ data: { object: { sha: context.sha } } }),
          },
        },
        request: async (route, params) => {
          calls.push([route, params]);
          return route.startsWith("POST")
            ? { data: { id: "deployment", page_url: "https://example.test" } }
            : { data: { status: "succeed" } };
        },
      },
      wait: async (ms) => {
        elapsed += ms;
      },
      now: () => elapsed,
    },
  };
}

test("Waits for the exact upload ID and deploys once without an artifact name lookup", async () => {
  const { options, artifact, calls, outputs } = fixture();
  const lookedUp = [];
  options.github.rest.actions.getArtifact = async ({ artifact_id }) => {
    lookedUp.push(artifact_id);
    if (lookedUp.length === 1)
      throw Object.assign(Error("Not found"), { status: 404 });
    return { data: artifact };
  };
  const response = options.github.request;
  options.github.request = async (route, params) => {
    if (calls.length === 1) {
      calls.push([route, params]);
      return { data: { status: "pending" } };
    }
    return response(route, params);
  };
  await deploy(options);
  assert.deepEqual(lookedUp, [42, 42]);
  assert.equal(calls.length, 3);
  assert.equal(calls[0][1].artifact_id, 42);
  assert.equal(calls[0][1].pages_build_version, options.context.sha);
  assert.equal(calls[0][1].oidc_token, "test-oidc");
  assert.equal(calls[2][1].deployment_id, "deployment");
  assert.deepEqual(outputs, [["page_url", "https://example.test"]]);
});

test("Rejects a stale or mismatched upload and non-main events before creating a deployment", async () => {
  const { options, artifact, calls } = fixture();
  artifact.workflow_run.head_sha = "b".repeat(40);
  await assert.rejects(deploy(options), /does not match this workflow/);
  options.context.ref = "refs/heads/fix";
  await assert.rejects(deploy(options), /requires a push to main/);
  assert.deepEqual(calls, []);
});

test("Missing artifact visibility reaches a deadline without deployment", async () => {
  const { options, calls } = fixture();
  options.github.rest.actions.getArtifact = async () => {
    throw Object.assign(Error("Not found"), { status: 404 });
  };
  await assert.rejects(deploy(options), /not visible within 60 seconds/);
  assert.deepEqual(calls, []);
});

test("An older run cannot deploy after main advances", async () => {
  const { options, calls } = fixture();
  options.github.rest.git.getRef = async () => ({
    data: { object: { sha: "b".repeat(40) } },
  });
  await assert.rejects(deploy(options), /no longer the tip of main/);
  assert.deepEqual(calls, []);
});

test("A terminal Pages error fails the job without posting another deployment", async () => {
  const { options, calls, outputs } = fixture();
  const request = options.github.request;
  options.github.request = async (route, params) =>
    route.startsWith("GET")
      ? { data: { status: "deployment_content_failed" } }
      : request(route, params);
  await assert.rejects(deploy(options), /deployment_content_failed/);
  assert.equal(calls.length, 1);
  assert.deepEqual(outputs, []);
});
