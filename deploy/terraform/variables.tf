variable "name" {
  description = "Prefix for everything created here"
  type        = string
  default     = "imgopt"
}

variable "region" {
  type    = string
  default = "us-east-2"
}

variable "aws_profile" {
  description = "AWS CLI profile; null uses the default credentials"
  type        = string
  default     = null
}

variable "github_repo" {
  description = "owner/name of the repository whose main branch may deploy"
  type        = string
}

variable "create_github_oidc_provider" {
  description = "false if the account already has the token.actions.githubusercontent.com provider (one per account)"
  type        = bool
  default     = true
}

variable "api_allowed_cidrs" {
  description = "Addresses that may reach the cluster's API. GitHub's runners have no fixed address, so deploying from GitHub needs 0.0.0.0/0; callers must still pass IAM."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "monthly_budget_usd" {
  type    = number
  default = 50
}

variable "alert_email" {
  description = "Gets an email at 80% of the budget, and when the forecast passes 100%. Null creates no budget."
  type        = string
  default     = null
}
