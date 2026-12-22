output "connect" {
  description = "Points kubectl at the cluster, then creates the app's namespace (the pipeline isn't allowed to)"
  value       = "aws eks update-kubeconfig --name ${aws_eks_cluster.main.name} --region ${var.region}; kubectl create namespace ${var.name}"
}

output "github_variables" {
  description = "Repository variables for .github/workflows/deploy.yml"
  value = {
    AWS_REGION          = var.region
    AWS_DEPLOY_ROLE_ARN = aws_iam_role.deploy.arn
    ECR_REPOSITORY_URL  = aws_ecr_repository.app.repository_url
    EKS_CLUSTER         = aws_eks_cluster.main.name
  }
}
