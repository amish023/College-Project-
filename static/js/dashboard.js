// Chart.js Dashboard Visualizations — Option 1B Glassmorphic Frosted Iris Theme
function initDashboardCharts(data) {
    if (!window.Chart) return;

    Chart.defaults.color = '#94a3b8';
    Chart.defaults.font.family = "'Plus Jakarta Sans', 'Inter', system-ui, sans-serif";

    const glassTooltip = {
        backgroundColor: 'rgba(11, 16, 38, 0.92)',
        titleColor: '#f8fafc',
        bodyColor: '#cbd5e1',
        borderColor: 'rgba(167, 139, 250, 0.35)',
        borderWidth: 1,
        padding: 12,
        cornerRadius: 12
    };

    const gridStyle = {
        color: 'rgba(255, 255, 255, 0.06)',
        drawBorder: false
    };

    // 1. Performance Trend (Line Chart with Iris Gradient Fill)
    const trendCtx = document.getElementById('performanceTrendChart');
    if (trendCtx) {
        const ctx = trendCtx.getContext('2d');
        const violetGrad = ctx.createLinearGradient(0, 0, 0, 260);
        violetGrad.addColorStop(0, 'rgba(139, 92, 246, 0.38)');
        violetGrad.addColorStop(1, 'rgba(139, 92, 246, 0.0)');

        const labels = data.trend && data.trend.length ? data.trend.map(t => t.submit_date) : ['Attempt 1', 'Attempt 2', 'Attempt 3'];
        const scores = data.trend && data.trend.length ? data.trend.map(t => t.score) : [65, 72, 85];
        const accuracies = data.trend && data.trend.length ? data.trend.map(t => t.accuracy) : [60, 70, 80];

        new Chart(trendCtx, {
            type: 'line',
            data: {
                labels: labels,
                datasets: [
                    {
                        label: 'Score (%)',
                        data: scores,
                        borderColor: '#a78bfa',
                        backgroundColor: violetGrad,
                        borderWidth: 2.5,
                        tension: 0.4,
                        fill: true,
                        pointRadius: 4,
                        pointBackgroundColor: '#a78bfa',
                        pointBorderColor: '#0b1024',
                        pointBorderWidth: 2
                    },
                    {
                        label: 'Accuracy (%)',
                        data: accuracies,
                        borderColor: '#38bdf8',
                        backgroundColor: 'transparent',
                        borderWidth: 2,
                        borderDash: [5, 5],
                        tension: 0.4,
                        pointRadius: 4,
                        pointBackgroundColor: '#38bdf8'
                    }
                ]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    x: { grid: { display: false } },
                    y: {
                        min: 0,
                        max: 100,
                        grid: gridStyle,
                        ticks: { callback: v => v + '%' }
                    }
                },
                plugins: {
                    legend: {
                        position: 'top',
                        labels: { usePointStyle: true, boxWidth: 8, color: '#cbd5e1' }
                    },
                    tooltip: glassTooltip
                }
            }
        });
    }

    // 2. Subject Performance (Bar Chart)
    const subjCtx = document.getElementById('subjectPerformanceChart');
    if (subjCtx) {
        const ctx = subjCtx.getContext('2d');
        const barGrad = ctx.createLinearGradient(0, 0, 0, 260);
        barGrad.addColorStop(0, '#a855f7');
        barGrad.addColorStop(1, '#38bdf8');

        const labels = data.subjects && data.subjects.length ? data.subjects.map(s => s.name) : ['Subject 1', 'Subject 2'];
        const values = data.subjects && data.subjects.length ? data.subjects.map(s => s.avg_acc) : [75, 82];

        new Chart(subjCtx, {
            type: 'bar',
            data: {
                labels: labels,
                datasets: [{
                    label: 'Average Accuracy (%)',
                    data: values,
                    backgroundColor: barGrad,
                    borderRadius: 8,
                    maxBarThickness: 42
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    x: { grid: { display: false } },
                    y: {
                        min: 0,
                        max: 100,
                        grid: gridStyle,
                        ticks: { callback: v => v + '%' }
                    }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: glassTooltip
                }
            }
        });
    }

    // 3. Topic Mastery Breakdown (Doughnut Chart)
    const masteryCtx = document.getElementById('topicMasteryChart');
    if (masteryCtx) {
        const strong = data.mastery ? data.mastery.strong : 0;
        const moderate = data.mastery ? data.mastery.moderate : 0;
        const weak = data.mastery ? data.mastery.weak : 0;

        new Chart(masteryCtx, {
            type: 'doughnut',
            data: {
                labels: ['Strong', 'Moderate', 'Weak'],
                datasets: [{
                    data: [strong, moderate, weak],
                    backgroundColor: ['#10b981', '#f59e0b', '#f43f5e'],
                    borderColor: 'rgba(11, 16, 38, 0.85)',
                    borderWidth: 3,
                    hoverOffset: 6
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: { usePointStyle: true, padding: 16, color: '#cbd5e1' }
                    },
                    tooltip: glassTooltip
                },
                cutout: '72%'
            }
        });
    }

    // 4. Weekly Study Hours (Bar Chart)
    const hoursCtx = document.getElementById('weeklyStudyHoursChart');
    if (hoursCtx) {
        const ctx = hoursCtx.getContext('2d');
        const cyanGrad = ctx.createLinearGradient(0, 0, 0, 260);
        cyanGrad.addColorStop(0, '#38bdf8');
        cyanGrad.addColorStop(1, 'rgba(99, 102, 241, 0.65)');

        const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
        const hours = [1.5, 2.0, 1.0, 2.5, 1.8, 3.0, 1.2];

        new Chart(hoursCtx, {
            type: 'bar',
            data: {
                labels: days,
                datasets: [{
                    label: 'Study Hours',
                    data: hours,
                    backgroundColor: cyanGrad,
                    borderRadius: 8,
                    maxBarThickness: 36
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    x: { grid: { display: false } },
                    y: {
                        min: 0,
                        grid: gridStyle,
                        ticks: { callback: v => v + 'h' }
                    }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: glassTooltip
                }
            }
        });
    }
}