import os
import json
import tempfile
import docker
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="SafeRun Code Execution API")

# Initialize the Docker client
try:
    docker_client = docker.from_env()
except Exception as e:
    print("Warning: Docker client could not start. Is Docker Desktop running?")
    docker_client = None

# Load mock test cases (replacing S3)
with open("test_cases.json", "r") as f:
    TEST_DATABASE = json.load(f)

class Submission(BaseModel):
    problem_id: str
    code: str  # The Python code submitted by the candidate

@app.post("/execute")
def execute_code(submission: Submission):
    if submission.problem_id not in TEST_DATABASE:
        raise HTTPException(status_code=404, detail="Problem not found")

    if not docker_client:
        raise HTTPException(
            status_code=500, 
            detail="Docker is not available on this host."
        )

    test_cases = TEST_DATABASE[submission.problem_id]
    results = []

    # Create a temporary directory to host the solution file
    with tempfile.TemporaryDirectory() as temp_dir:
        for index, test in enumerate(test_cases):
            # We wrap the user code to accept inputs and print the output
            wrapped_code = f"""
import sys
# Inject test inputs as function arguments
inputs = [{test['input']}]
{submission.code}
# Assume candidate defined a function named 'solution'
try:
    result = solution(*inputs)
    print(result, end='')
except Exception as e:
    print(f"Error: {{e}}", end='')
"""
            # Write the code to a temporary file
            file_path = os.path.join(temp_dir, "solution.py")
            with open(file_path, "w") as f:
                f.write(wrapped_code)

            try:
                # Run the container securely
                container = docker_client.containers.run(
                    image="saferun-runner:latest",
                    volumes={temp_dir: {"bind": "/app", "mode": "ro"}}, # Read-only mount
                    network_mode="none",       # Block internet access
                    mem_limit="50m",           # Cap memory usage
                    nano_cpus=500000000,       # Limit to 0.5 CPU core
                    detach=True
                )

                # Wait for execution with a timeout limit (e.g., 3 seconds)
                try:
                    result_status = container.wait(timeout=3)
                    logs = container.logs().decode("utf-8").strip()
                except Exception:
                    container.kill()
                    logs = "Timeout Limit Exceeded"
                finally:
                    container.remove()

                is_correct = logs == test["expected"]
                results.append({
                    "test_case": index + 1,
                    "expected": test["expected"],
                    "actual": logs,
                    "passed": is_correct
                })

            except Exception as container_err:
                results.append({
                    "test_case": index + 1,
                    "error": str(container_err),
                    "passed": False
                })

    return {
        "problem_id": submission.problem_id,
        "results": results,
        "all_passed": all(r.get("passed", False) for r in results)
    }