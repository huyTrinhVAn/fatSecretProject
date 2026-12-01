variable "region" {
  type    = string
  default = "us-east-1" # close to the Claude API and fatsecret (both US)
}

variable "ssm_prefix" {
  type    = string
  default = "/nutriguard"
}

variable "lambda_zip" {
  type    = string
  default = "../build/lambda.zip" # python infra/build_lambda.py
}

variable "agent_model" {
  type    = string
  default = "claude-haiku-5-5"
}

variable "nat_instance_type" {
  # t4g.nano was refused: this account is on the AWS Free plan, which only allows
  # free-tier eligible types (t4g.micro is one; same arm64 AMI).
  type    = string
  default = "t4g.micro"
}

variable "reserved_concurrency" {
  # -1 = no reservation. This account's Lambda concurrency limit is 10 (new-account
  # default) and AWS keeps 10 unreserved, so nothing can be reserved until the limit is
  # raised. Spend is capped instead by the x-api-key and the Anthropic console limit.
  description = "Caps parallel requests (and spend); -1 = none."
  type        = number
  default     = -1
}

variable "langfuse_host" {
  type    = string
  default = "https://cloud.langfuse.com" # EU region
}
