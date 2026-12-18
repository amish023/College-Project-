// Chart.js Dashboard Visualizations — Option C Futuristic AI Platform Theme
function initDashboardCharts(data) {
    if (!window.Chart) return;

    Chart.defaults.color = '#94A3B8';
    Chart.defaults.font.family = "'Plus Jakarta Sans', 'Inter', system-ui, sans-serif";

    const tooltipStyle = {
        backgroundColor: '#0D1528',
        titleColor: '#F8FAFC',
        bodyColor: '#CBD5E1',
        borderColor: '#253653',
        borderWidth: 1,
        padding: 12,
        cornerRadius: 10
    };

    const gridStyle = {
        color: 'rgba(148, 163, 184, 0.1)',
        drawBorder: false
    };

    // 1. Performance Trend (Real Assignment Attempts)
    const trendCtx = document.getElementById('performanceTrendChart');
    if (trendCtx) {
        const ctx = trendCtx.getContext('2d');
        const blueGrad = ctx.createLinearGradient(0, 0, 0, 260);
        blueGrad.addColorStop(0, 'rgba(56, 189, 248, 0.34)');
        blueGrad.addColorStop(1, 'rgba(56, 189, 248, 0.0)');

        const hasTrend = data.trend && data.trend.length > 0;
        const labels = hasTrend ? data.trend.map(t => t.submit_date) : ['No attempts yet'];
        const scores = hasTrend ? data.trend.map(t => t.score) : [0];
        const accuracies = hasTrend ? data.trend.map(t => t.accuracy) : [0];

        new Chart(trendCtx, {
            type: 'line',
            data: {
                labels: labels,
                datasets: [
                    {
                        label: 'Score (%)',
                        data: scores,
                        borderColor: '#38BDF8',
                        backgroundColor: blueGrad,
                        borderWidth: 2.5,
                        tension: 0.38,
                        fill: true,
                        pointRadius: 4,
                        pointBackgroundColor: '#38BDF8',
                        pointBorderColor: '#080D1B',
                        pointBorderWidth: 2
                    },
                    {
                        label: 'Accuracy (%)',
                        data: accuracies,
                        borderColor: '#8B5CF6',
                        backgroundColor: 'transparent',
                        borderWidth: 2,
                        borderDash: [5, 5],
                        tension: 0.38,
                        pointRadius: 4,
                        pointBackgroundColor: '#8B5CF6'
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
                        labels: { usePointStyle: true, boxWidth: 8, color: '#CBD5E1' }
                    },
                    tooltip: tooltipStyle
                }
            }
        });
    }

    // 2. Subject-Wise Performance (Real Subject Avg Accuracy)
    const subjCtx = document.getElementById('subjectPerformanceChart');
    if (subjCtx) {
        const ctx = subjCtx.getContext('2d');
        const barGrad = ctx.createLinearGradient(0, 0, 0, 260);
        barGrad.addColorStop(0, '#38BDF8');
        barGrad.addColorStop(1, '#8B5CF6');

        const hasSubj = data.subjects && data.subjects.length > 0;
        const labels = hasSubj ? data.subjects.map(s => s.name) : ['No active subjects'];
        const values = hasSubj ? data.subjects.map(s => s.avg_acc) : [0];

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
                    tooltip: tooltipStyle
                }
            }
        });
    }

    // 3. Topic Mastery Distribution (Real ML Mastery Counts)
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
                    backgroundColor: ['#10B981', '#F59E0B', '#EF4444'],
                    borderColor: '#121E35',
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
                        labels: { usePointStyle: true, padding: 16, color: '#CBD5E1' }
                    },
                    tooltip: tooltipStyle
                },
                cutout: '70%'
            }
        });
    }

    // 4. Planned Study Activity by Day (Derived from real study_tasks rows)
    const hoursCtx = document.getElementById('weeklyStudyHoursChart');
    if (hoursCtx) {
        const ctx = hoursCtx.getContext('2d');
        const cyanGrad = ctx.createLinearGradient(0, 0, 0, 260);
        cyanGrad.addColorStop(0, '#38BDF8');
        cyanGrad.addColorStop(1, 'rgba(99, 102, 241, 0.55)');

        const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
        const totals = { Mon: 0, Tue: 0, Wed: 0, Thu: 0, Fri: 0, Sat: 0, Sun: 0 };
        if (Array.isArray(data.plannedTasks)) {
            data.plannedTasks.forEach(t => {
                if (t.day && Object.prototype.hasOwnProperty.call(totals, t.day)) {
                    totals[t.day] += (Number(t.duration) || 0) / 60.0;
                }
            });
        }
        const hours = days.map(d => Number(totals[d].toFixed(2)));

        new Chart(hoursCtx, {
            type: 'bar',
            data: {
                labels: days,
                datasets: [{
                    label: 'Planned Hours',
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
                        suggestedMax: 2,
                        grid: gridStyle,
                        ticks: { callback: v => v + 'h' }
                    }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: tooltipStyle
                }
            }
        });
    }
}
